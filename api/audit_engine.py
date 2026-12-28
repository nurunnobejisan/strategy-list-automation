from __future__ import annotations

"""Smart Multi-Signal Ground Truth Crawler, High-Recall Directory Discovery, and Audit Engine."""

import asyncio
import json
import os
import random
import re
from urllib.parse import urlparse, quote_plus, urljoin, parse_qsl, urlencode, urlunparse
import httpx
from bs4 import BeautifulSoup

from api.cache import get_cached, set_cached, make_key

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

TIMEOUT = httpx.Timeout(connect=3.0, read=4.5, write=3.0, pool=3.0)
PHONE_RE = re.compile(r"(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}")
EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
ADDRESS_RE = re.compile(
    r"\b\d{1,5}\s+[A-Za-z0-9.\s]{2,40}\s+(?:St|Street|Ave|Avenue|Blvd|Boulevard|Rd|Road|Dr|Drive|Ln|Lane|Way|Pkwy|Parkway|Hwy|Highway|Ct|Court|Pl|Place)\b[^\n]{0,40},\s*[A-Za-z\s]{2,25},?\s*[A-Z]{2}\s*\d{5}(?:-\d{4})?\b"
)
LEGAL_SUFFIX_RE = re.compile(r"\b(?:llc|inc|corp|co|ltd|lp|llp)\b\.?", re.IGNORECASE)
GENERIC_PATH_RE = re.compile(
    r"/(?:search|tag|tags|category|categories|city|cities|state|states|directory|blog|news|article|articles|press)(?:/|\?|$)|\.pdf(?:\?|$)",
    re.IGNORECASE,
)

SCHEMA_TYPES = {
    "LocalBusiness", "Hotel", "LodgingBusiness", "Organization",
    "Restaurant", "EventVenue", "Motel", "Resort", "BedAndBreakfast",
}


SOFT_404_RE = re.compile(r"(?:page not found|listing removed|404 not found|no longer available)", re.IGNORECASE)


def clean_preview_url(url: str) -> str:
    """Strip utm_*, fbclid, gclid, and text-fragment highlights from Preview URLs."""
    if not url:
        return ""
    p = urlparse(url.strip())
    qs = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
          if not k.lower().startswith("utm_") and k.lower() not in ("fbclid", "gclid", "mc_cid", "mc_eid", "ref", "igshid")]
    frag = "" if p.fragment.startswith(":~:text=") else p.fragment
    return urlunparse((p.scheme, p.netloc, p.path, p.params, urlencode(qs), frag))


def normalize_domain(url: str) -> str:
    """Extract clean root domain without www, protocol, or port."""
    parsed = urlparse(url if "://" in url else f"https://{url}")
    host = (parsed.netloc or parsed.path).lower().split(":")[0]
    return host.removeprefix("www.")


def normalize_phone(phone: str) -> str:
    """Keep only last 10 digits for E.164/US comparison."""
    digits = re.sub(r"\D", "", phone or "")
    return digits[-10:] if len(digits) >= 10 else digits


def strip_legal_suffixes(name: str) -> str:
    """Remove LLC, Inc, Co., etc. for broader search recall."""
    cleaned = LEGAL_SUFFIX_RE.sub("", name or "")
    return re.sub(r"\s{2,}", " ", cleaned).strip(" ,.-")


async def _fetch_with_retry(client: httpx.AsyncClient, url: str, method: str = "GET", **kwargs) -> httpx.Response | None:
    """Fetch URL with exponential backoff + jitter on 429/5xx."""
    for attempt in range(3):
        try:
            resp = await client.request(method, url, **kwargs)
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                ra = resp.headers.get("Retry-After")
                delay = float(ra) if (ra and ra.isdigit() and float(ra) <= 3.0) else ((0.4 * (2 ** attempt)) + random.uniform(0, 0.25))
                await asyncio.sleep(delay)
                continue
            return resp
        except (httpx.TimeoutException, httpx.NetworkError):
            if attempt < 2:
                await asyncio.sleep(0.3 * (2 ** attempt))
                continue
            return None
        except Exception:
            return None
    return None


def _extract_json_ld(soup: BeautifulSoup) -> dict:
    """Parse all JSON-LD blocks including @graph arrays."""
    info = {"same_as": []}
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except Exception:
            continue
        nodes = []
        if isinstance(data, dict):
            nodes.extend(data.get("@graph", []) if isinstance(data.get("@graph"), list) else [data])
        elif isinstance(data, list):
            nodes.extend(data)

        for item in nodes:
            if not isinstance(item, dict):
                continue
            item_type = item.get("@type", "")
            types = set(item_type if isinstance(item_type, list) else [item_type])
            if types and not (types & SCHEMA_TYPES) and not item.get("address"):
                continue
            if item.get("name") and not info.get("name"):
                info["name"] = str(item["name"]).strip()
            if item.get("telephone") and not info.get("phone"):
                info["phone"] = str(item["telephone"]).strip()
            if item.get("email") and not info.get("email"):
                info["email"] = str(item["email"]).strip()
            if item.get("description") and not info.get("description"):
                info["description"] = str(item["description"]).strip()[:240]
            same_as = item.get("sameAs")
            if isinstance(same_as, list):
                info["same_as"].extend(str(u).strip() for u in same_as if isinstance(u, str))
            elif isinstance(same_as, str):
                info["same_as"].append(same_as.strip())
            addr = item.get("address")
            if isinstance(addr, dict) and not info.get("address"):
                parts = [
                    addr.get("streetAddress", ""),
                    addr.get("addressLocality", ""),
                    addr.get("addressRegion", ""),
                    addr.get("postalCode", ""),
                ]
                joined = ", ".join(str(p).strip() for p in parts if p and str(p).strip())
                if joined:
                    info["address"] = joined
                    info["city"] = str(addr.get("addressLocality", "")).strip()
    return info


def _extract_address_from_soup(soup: BeautifulSoup, text: str) -> str:
    addr_tag = soup.find("address")
    if addr_tag:
        t = addr_tag.get_text(" ", strip=True)
        if len(t) > 8:
            return t[:140]
    m = ADDRESS_RE.search(text)
    return m.group(0).strip() if m else ""


def _collect_outbound_links(soup: BeautifulSoup, known_domains: set[str], target_domain: str) -> dict[str, str]:
    """Map outbound <a href> links matching any target directory domain."""
    matches = {}
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href.startswith(("http://", "https://")):
            continue
        dom = normalize_domain(href)
        if dom and dom != target_domain and dom in known_domains and dom not in matches:
            matches[dom] = href
    return matches


async def extract_ground_truth(website_url: str, known_domains: set[str] | None = None) -> dict:
    """Crawl homepage + up to 3 internal pages in parallel for Ground Truth & outbound links."""
    if not website_url.startswith(("http://", "https://")):
        website_url = f"https://{website_url}"

    domain = normalize_domain(website_url)
    known_domains = known_domains or set()
    raw_slug = max(
        [seg for seg in urlparse(website_url).path.split("/") if len(seg) > 8 and "-" in seg],
        key=len,
        default=domain.split(".")[0],
    )
    # Strip leading hotel/property codes like "bnaglpy-" from Hilton/Marriott URLs
    clean_slug = re.sub(r"^[a-z]{5,8}-(?=[a-z]+-)", "", raw_slug.lower())
    slug_name = clean_slug.replace("-", " ").title()
    result = {
        "website_url": website_url,
        "domain": domain,
        "business_name": slug_name,
        "phone": "",
        "email": "",
        "address": "",
        "city": "",
        "description": "",
        "title": "",
        "outbound_matches": {},
        "confidence": {"name": "low", "phone": "low", "address": "low", "domain": "high"},
        "error": None,
    }

    async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True, timeout=TIMEOUT) as client:
        resp = await _fetch_with_retry(client, website_url)
        # Smart Fallback Fetcher (r.jina.ai) for 403/503 or minimal SPA shells
        visible_len = len(BeautifulSoup(resp.text, "html.parser").get_text(" ", strip=True)) if resp and resp.text else 0
        if not resp or resp.status_code in (403, 503) or (resp.status_code >= 400) or visible_len < 300:
            jina_resp = await _fetch_with_retry(client, f"https://r.jina.ai/{website_url}", timeout=httpx.Timeout(6.0, connect=3.0))
            if jina_resp and jina_resp.status_code == 200 and len(jina_resp.text) > 100:
                jtext = jina_resp.text
                title_m = re.search(r"^Title:\s*(.+)$", jtext, re.MULTILINE)
                if title_m:
                    raw_t = title_m.group(1).strip().split(" | ")[0].split(" - ")[0].strip()
                    if raw_t and len(raw_t) > 3 and "://" not in raw_t and not raw_t.lower().startswith("www."):
                        result["business_name"] = raw_t
                if not result["phone"]:
                    # Filter out decimal numbers like 102017.1797
                    valid_phones = [
                        ph.strip() for ph in PHONE_RE.findall(jtext)
                        if "." not in ph or re.search(r"\d{3}\.\d{3}\.\d{4}", ph)
                    ]
                    if valid_phones:
                        result["phone"] = valid_phones[0]
                if not result["email"]:
                    em = [e for e in EMAIL_RE.findall(jtext) if not e.endswith((".png", ".jpg", ".svg"))]
                    if em:
                        result["email"] = em[0].strip()
                if not result["address"]:
                    m = ADDRESS_RE.search(jtext)
                    if m:
                        result["address"] = m.group(0).strip()
                if not resp or resp.status_code >= 400:
                    result["error"] = f"Primary HTTP {resp.status_code if resp else 'fail'} (recovered via reader)"
                    result["confidence"]["name"] = "medium"
                    result["confidence"]["phone"] = "medium" if result["phone"] else "low"
                    result["confidence"]["address"] = "medium" if result["address"] else "low"
                    return result
            elif not resp or resp.status_code >= 400:
                # Tier 3: Enrich phone & address from search snippets when both direct and reader fetches fail
                if result["business_name"] and (not result["phone"] or not result["address"]):
                    try:
                        cands = await _run_search_query(client, f'"{result["business_name"]}" phone address')
                        for c in cands:
                            snip = f"{c.get('title', '')} {c.get('snippet', '')}"
                            if not result["phone"]:
                                phs = [p.strip() for p in PHONE_RE.findall(snip) if "." not in p or re.search(r"\d{3}\.\d{3}\.\d{4}", p)]
                                if phs:
                                    result["phone"] = phs[0]
                            if not result["address"]:
                                am = ADDRESS_RE.search(snip)
                                if am:
                                    result["address"] = am.group(0).strip()
                    except Exception:
                        pass
                result["error"] = f"HTTP {resp.status_code}" if resp else "Connection failed"
                return result

        # Update canonical final domain after redirects
        result["domain"] = normalize_domain(str(resp.url))
        soup = BeautifulSoup(resp.text, "html.parser")

        def _absorb_page(page_soup: BeautifulSoup):
            ld = _extract_json_ld(page_soup)
            for k in ("phone", "email", "address", "city", "description"):
                if not result[k] and ld.get(k):
                    result[k] = ld[k]
            for u in ld.get("same_as", []):
                dom = normalize_domain(u)
                if dom in known_domains and dom not in result["outbound_matches"]:
                    result["outbound_matches"][dom] = u

            result["outbound_matches"].update(
                _collect_outbound_links(page_soup, known_domains, result["domain"])
            )

            for a in page_soup.find_all("a", href=True):
                href = a["href"].strip()
                if href.startswith("tel:") and not result["phone"]:
                    result["phone"] = href[4:].strip()
                elif href.startswith("mailto:") and not result["email"]:
                    result["email"] = href[7:].split("?")[0].strip()

            text = page_soup.get_text(" ", strip=True)
            if not result["phone"]:
                phones = PHONE_RE.findall(text)
                if phones:
                    result["phone"] = phones[0].strip()
            if not result["email"]:
                emails = [e for e in EMAIL_RE.findall(text) if not e.endswith((".png", ".jpg", ".svg"))]
                if emails:
                    result["email"] = emails[0].strip()
            if not result["address"]:
                result["address"] = _extract_address_from_soup(page_soup, text)
            return ld

        ld_home = _absorb_page(soup)
        og_site = soup.find("meta", property="og:site_name")
        og_title = soup.find("meta", property="og:title")
        title_tag = soup.title.string.strip() if soup.title and soup.title.string else ""
        h1_tag = soup.find("h1")
        h1_text = h1_tag.get_text(" ", strip=True) if h1_tag else ""
        meta_desc = soup.find("meta", attrs={"name": "description"})

        raw_name = (
            ld_home.get("name")
            or (og_site.get("content", "").strip() if og_site else "")
            or (og_title.get("content", "").strip() if og_title else "")
            or title_tag
            or h1_text
        )
        if raw_name:
            clean_name = re.split(r"\s*[\|\-–—:]\s*", raw_name)[0].strip()
            if len(clean_name) >= 3:
                result["business_name"] = clean_name
        if not result["description"] and meta_desc and meta_desc.get("content"):
            result["description"] = meta_desc["content"].strip()[:240]
        result["title"] = title_tag

        # Fetch up to 3 high-signal internal pages in parallel if needed
        internal_urls = [urljoin(str(resp.url), p) for p in ("/contact", "/contact-us", "/about")]
        sub_resps = await asyncio.gather(*(_fetch_with_retry(client, u) for u in internal_urls))
        for sr in sub_resps:
            if sr and sr.status_code == 200:
                _absorb_page(BeautifulSoup(sr.text, "html.parser"))

        # Serper Google Search fallback for address if still empty (works globally)
        serper_key = os.getenv("SERPER_API_KEY", "").strip()
        if not result["address"] and serper_key and result["business_name"]:
            sr_addr = await _fetch_with_retry(
                client,
                "https://google.serper.dev/search",
                method="POST",
                headers={"X-API-KEY": serper_key, "Content-Type": "application/json"},
                json={"q": f'"{result["business_name"]}" {result["domain"]} address', "num": 2},
            )
            if sr_addr and sr_addr.status_code == 200:
                data = sr_addr.json()
                kg = data.get("knowledgeGraph", {})
                if kg.get("address"):
                    result["address"] = kg["address"]
                elif data.get("places"):
                    result["address"] = data["places"][0].get("address", "")
                else:
                    for item in data.get("organic", [])[:2]:
                        snip = item.get("snippet", "")
                        m = ADDRESS_RE.search(snip)
                        if m:
                            result["address"] = m.group(0).strip()
                            break

    result["confidence"] = {
        "name": "high" if result["business_name"] != slug_name else "medium",
        "phone": "high" if result["phone"] else "low",
        "address": "high" if result["address"] else "low",
        "domain": "high",
    }
    if not result["city"] and result["address"] and "," in result["address"]:
        parts = [p.strip() for p in result["address"].split(",")]
        if len(parts) >= 2 and parts[-2]:
            result["city"] = parts[-2]
    result["extraction_source"] = (
        "search_enrichment" if result.get("error") and (result["phone"] or result["address"])
        else ("url_slug_only" if result.get("error") else "direct_html")
    )
    return result


def _score_candidate(url: str, title: str, snippet: str, dir_domain: str, ground_truth: dict) -> int:
    """Score search candidate URL; reject generic index/search pages."""
    if dir_domain not in normalize_domain(url):
        return -100
    if GENERIC_PATH_RE.search(urlparse(url).path):
        return -50

    score = 0
    haystack = f"{url} {title} {snippet}".lower()
    core_words = [w for w in strip_legal_suffixes(ground_truth["business_name"]).lower().split() if len(w) > 2]
    hits = sum(1 for w in core_words[:5] if w in haystack)
    if len(core_words) >= 3 and hits < 2:
        return -20
    score += hits * 20

    gt_phone = normalize_phone(ground_truth.get("phone", ""))
    gt_city = (ground_truth.get("city") or "").strip().lower()
    city_match = bool(gt_city and (gt_city in haystack or gt_city.replace(" ", "-") in haystack))
    if len(core_words) >= 3 and gt_city and not city_match and (not gt_phone or gt_phone not in re.sub(r"\D", "", haystack)):
        return -40

    if ground_truth["domain"] in haystack:
        score += 40
    if gt_phone and gt_phone in re.sub(r"\D", "", haystack):
        score += 35
    if gt_city and gt_city in haystack:
        score += 15
    return score


_SEARCH_SEMS: dict[int, asyncio.Semaphore] = {}


def _get_search_sem() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    lid = id(loop)
    sem = _SEARCH_SEMS.get(lid)
    if sem is None:
        sem = asyncio.Semaphore(6)
        _SEARCH_SEMS[lid] = sem
    return sem


async def _run_search_query(client: httpx.AsyncClient, query: str) -> list[dict]:
    """Run Serper.dev (primary) or DuckDuckGo HTML (fallback) and return top 5 candidates."""
    serper_key = os.getenv("SERPER_API_KEY", "").strip()
    if serper_key:
        r = await _fetch_with_retry(
            client,
            "https://google.serper.dev/search",
            method="POST",
            headers={"X-API-KEY": serper_key, "Content-Type": "application/json"},
            json={"q": query, "num": 5},
        )
        if r and r.status_code == 200:
            return [
                {"url": i.get("link", ""), "title": i.get("title", ""), "snippet": i.get("snippet", "")}
                for i in r.json().get("organic", [])[:5]
                if i.get("link")
            ]

    site_dom = ""
    if "site:" in query:
        site_dom = query.split("site:", 1)[1].split()[0].strip().lower().lstrip("www.")

    # Yahoo Search (primary free engine — reliably returns 200 OK with organic results)
    yahoo_url = f"https://search.yahoo.com/search?p={quote_plus(query)}"
    async with _get_search_sem():
        ry = await _fetch_with_retry(client, yahoo_url)
    if ry and ry.status_code == 200:
        from urllib.parse import unquote
        ysoup = BeautifulSoup(ry.text, "html.parser")
        yresults = []
        seen_y = set()
        for a in ysoup.select("a[href]"):
            href = a.get("href", "")
            if "/RU=" in href:
                try:
                    href = unquote(href.split("/RU=", 1)[1].split("/RK=", 1)[0])
                except Exception:
                    pass
            if not href.startswith("http") or "yahoo.com" in href.lower() or "bing.com" in href.lower():
                continue
            if site_dom and site_dom not in href.lower():
                continue
            if href in seen_y:
                continue
            seen_y.add(href)
            yresults.append({"url": href, "title": a.get_text(" ", strip=True), "snippet": ""})
            if len(yresults) >= 5:
                break
        if yresults:
            return yresults

    # Bing HTML fallback (with ck/a base64 decode & site_dom filter)
    bing_url = f"https://www.bing.com/search?q={quote_plus(query)}"
    async with _get_search_sem():
        rb = await _fetch_with_retry(client, bing_url)
    if rb and rb.status_code == 200:
        bsoup = BeautifulSoup(rb.text, "html.parser")
        bresults = []
        for li in bsoup.select("li.b_algo h2 a")[:5]:
            href = li.get("href", "")
            if "bing.com/ck/a" in href:
                from urllib.parse import parse_qs
                import base64
                u_param = parse_qs(urlparse(href).query).get("u", [""])[0]
                if u_param.startswith("a1") and len(u_param) > 2:
                    b64 = u_param[2:] + "=" * (-len(u_param[2:]) % 4)
                    try:
                        href = base64.urlsafe_b64decode(b64).decode("utf-8", errors="ignore")
                    except Exception:
                        pass
            if href and href.startswith("http") and "bing.com/ck/a" not in href:
                if not site_dom or site_dom in href.lower():
                    bresults.append({"url": href, "title": li.get_text(" ", strip=True), "snippet": ""})
        if bresults:
            return bresults

    # DuckDuckGo HTML fallback (last resort — often returns 202 CAPTCHA from datacenter IPs)
    ddg_url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
    async with _get_search_sem():
        r = await _fetch_with_retry(client, ddg_url)
    if r and r.status_code == 200:
        soup = BeautifulSoup(r.text, "html.parser")
        results = []
        for a in soup.select("a.result__a")[:5]:
            href = a.get("href", "")
            if href and (not site_dom or site_dom in href.lower()):
                results.append({"url": href, "title": a.get_text(" ", strip=True), "snippet": ""})
        if results:
            return results
    return []


async def search_directory(client: httpx.AsyncClient, dir_domain: str, ground_truth: dict) -> str | None:
    """Query waterfall: exact brand -> core brand (no LLC/Inc) -> domain."""
    brand = ground_truth["business_name"]
    core_brand = strip_legal_suffixes(brand)
    queries = [f'site:{dir_domain} "{brand}"']
    if core_brand and core_brand.lower() != brand.lower():
        queries.append(f'site:{dir_domain} "{core_brand}"')
    queries.append(f'site:{dir_domain} "{ground_truth["domain"]}"')

    for q in queries:
        candidates = await _run_search_query(client, q)
        scored = [
            (_score_candidate(c["url"], c["title"], c["snippet"], dir_domain, ground_truth), c["url"])
            for c in candidates
        ]
        scored = [item for item in scored if item[0] >= 20]
        if scored:
            scored.sort(key=lambda x: x[0], reverse=True)
            return scored[0][1]
    return None


async def audit_listing(
    client: httpx.AsyncClient,
    directory: dict,
    ground_truth: dict,
    force_refresh: bool = False,
) -> tuple[dict, bool]:
    """Audit a single directory with TTL cache and strict verification. Returns (row, cache_hit)."""
    dir_name = directory["name"]
    dir_url = directory["url"]
    dir_domain = normalize_domain(dir_url)
    signup_url = directory.get("signup_url", "")
    dir_type = directory.get("type", "Directory")

    cache_key = make_key(ground_truth["domain"], dir_domain)
    if not force_refresh:
        cached = get_cached(cache_key)
        if cached:
            return cached, True

    # Step 1: Direct Outbound Match from client website
    source = "outbound_link"
    preview_url = ground_truth.get("outbound_matches", {}).get(dir_domain)
    if not preview_url:
        source = "search"
        preview_url = await search_directory(client, dir_domain, ground_truth)
    preview_url = clean_preview_url(preview_url or "")

    opp_status = "Paid listing" if "paid" in dir_type.lower() else "AM Approved"

    if not preview_url:
        note_parts = [f"Type: {dir_type}."]
        if signup_url:
            note_parts.append(f"Submit/Signup: {signup_url}")
        else:
            note_parts.append("No listing found; check site for submission or contact email.")
        row = {
            "site_name": dir_name,
            "site_url": dir_url,
            "domain_authority": directory.get("domain_authority", ""),
            "preview_url": "",
            "signup_url": signup_url,
            "outreach_status": opp_status,
            "outreach_notes": " ".join(note_parts),
            "am_review_status": "Not started",
        }
        set_cached(cache_key, row)
        return row, False

    from api.verifier import verify_listing_url
    v = await verify_listing_url(preview_url, ground_truth, client)
    row = {
        "site_name": dir_name,
        "site_url": dir_url,
        "domain_authority": directory.get("domain_authority", ""),
        "preview_url": preview_url if v["outreach_status"] != "Opportunity" else "",
        "signup_url": signup_url,
        "outreach_status": v["outreach_status"],
        "outreach_notes": v["outreach_notes"],
        "am_review_status": v["am_review_status"],
        "verification_method": v["verification_method"],
        "source": source,
    }
    set_cached(cache_key, row)
    return row, False


def compute_nap_consistency_score(ground_truth: dict, audit_rows: list[dict]) -> dict:
    """Compute 0-100 NAP Consistency Score across active listings (Already Exist & Exist with Error)."""
    active = [r for r in audit_rows if r.get("outreach_status") in ("Already Exist", "Exist with Error")]
    if not active:
        return {
            "score": None,
            "grade": "N/A",
            "active_listings_count": 0,
            "exact_match_count": 0,
            "error_count": 0,
            "field_accuracy": {"domain_pct": 0, "name_pct": 0, "phone_pct": 0, "address_pct": 0},
            "top_issues": ["No active listings found yet"],
        }

    has_addr = bool((ground_truth.get("address") or "").strip())
    has_phone = bool(normalize_phone(ground_truth.get("phone", "")))
    w_dom, w_name = 0.35, 0.30
    w_phone = 0.25 if has_phone else 0.0
    w_addr = 0.10 if has_addr else 0.0
    total_w = w_dom + w_name + w_phone + w_addr

    dom_scores, name_scores, phone_scores, addr_scores = [], [], [], []
    exact_count = 0
    url_errors = 0
    phone_errors = 0

    for r in active:
        notes = (r.get("outreach_notes") or "").lower()
        is_exact = r.get("outreach_status") == "Already Exist"
        if is_exact:
            exact_count += 1
            dom_scores.append(1.0)
            name_scores.append(1.0)
            phone_scores.append(1.0)
            addr_scores.append(1.0)
        else:
            d_ok = 0.0 if ("website" in notes or "url" in notes or "http" in notes or "soft-404" in notes) else 1.0
            n_ok = 0.5 if "partial business name" in notes else (0.0 if "name mismatch" in notes else 1.0)
            p_ok = 0.0 if "phone" in notes else 1.0
            a_ok = 0.0 if "address" in notes else 1.0
            if d_ok == 0.0:
                url_errors += 1
            if p_ok == 0.0:
                phone_errors += 1
            dom_scores.append(d_ok)
            name_scores.append(n_ok)
            phone_scores.append(p_ok)
            addr_scores.append(a_ok)

    avg = lambda xs: sum(xs) / len(xs) if xs else 0.0
    d_avg, n_avg, p_avg, a_avg = avg(dom_scores), avg(name_scores), avg(phone_scores), avg(addr_scores)
    weighted = (d_avg * w_dom + n_avg * w_name + p_avg * w_phone + a_avg * w_addr) / total_w
    score = round(weighted * 100)
    grade = "A" if score >= 90 else "B" if score >= 80 else "C" if score >= 70 else "D" if score >= 60 else "F"

    issues = []
    if phone_errors:
        issues.append(f"{phone_errors} listings have phone mismatches or missing numbers")
    if url_errors:
        issues.append(f"{url_errors} listings point to outdated or non-canonical URLs")

    return {
        "score": score,
        "grade": grade,
        "active_listings_count": len(active),
        "exact_match_count": exact_count,
        "error_count": len(active) - exact_count,
        "field_accuracy": {
            "domain_pct": round(d_avg * 100),
            "name_pct": round(n_avg * 100),
            "phone_pct": round(p_avg * 100) if has_phone else 100,
            "address_pct": round(a_avg * 100) if has_addr else 100,
        },
        "top_issues": issues,
    }
