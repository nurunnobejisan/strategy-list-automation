"""Professional Ground Truth Crawler, Directory Search, and Listing Audit Engine."""

import json
import os
import re
from urllib.parse import urlparse, quote_plus, urljoin
import httpx
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

PHONE_RE = re.compile(r"(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}")
EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
ADDRESS_RE = re.compile(
    r"\b\d{1,5}\s+[A-Za-z0-9.\s]{2,40}\s+(?:St|Street|Ave|Avenue|Blvd|Boulevard|Rd|Road|Dr|Drive|Ln|Lane|Way|Pkwy|Parkway|Hwy|Highway|Ct|Court|Pl|Place)\b[^\n]{0,40},\s*[A-Za-z\s]{2,25},?\s*[A-Z]{2}\s*\d{5}(?:-\d{4})?\b"
)


def _extract_address_from_soup(soup: BeautifulSoup, text: str) -> str:
    """Extract street address from <address> tag or US address regex."""
    addr_tag = soup.find("address")
    if addr_tag:
        t = addr_tag.get_text(" ", strip=True)
        if len(t) > 8:
            return t[:140]
    m = ADDRESS_RE.search(text)
    return m.group(0).strip() if m else ""


def normalize_domain(url: str) -> str:
    """Extract clean root domain without www."""
    parsed = urlparse(url if "://" in url else f"https://{url}")
    host = (parsed.netloc or parsed.path).lower().split(":")[0]
    return host.removeprefix("www.")


def normalize_phone(phone: str) -> str:
    """Keep only last 10 digits for comparison."""
    digits = re.sub(r"\D", "", phone or "")
    return digits[-10:] if len(digits) >= 10 else digits


def _parse_json_ld(soup: BeautifulSoup) -> dict:
    """Extract structured Schema.org data (Hotel, LocalBusiness, Organization)."""
    info = {}
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except Exception:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("name") and not info.get("name"):
                info["name"] = str(item["name"]).strip()
            if item.get("telephone") and not info.get("phone"):
                info["phone"] = str(item["telephone"]).strip()
            if item.get("email") and not info.get("email"):
                info["email"] = str(item["email"]).strip()
            if item.get("description") and not info.get("description"):
                info["description"] = str(item["description"]).strip()[:240]
            addr = item.get("address")
            if isinstance(addr, dict) and not info.get("address"):
                parts = [
                    addr.get("streetAddress", ""),
                    addr.get("addressLocality", ""),
                    addr.get("addressRegion", ""),
                    addr.get("postalCode", ""),
                ]
                joined = ", ".join(p.strip() for p in parts if p and str(p).strip())
                if joined:
                    info["address"] = joined
                    info["city"] = str(addr.get("addressLocality", "")).strip()
    return info


async def extract_ground_truth(website_url: str) -> dict:
    """Crawl target website + contact/about pages to extract full NAP & Ground Truth."""
    if not website_url.startswith(("http://", "https://")):
        website_url = f"https://{website_url}"

    domain = normalize_domain(website_url)
    result = {
        "website_url": website_url,
        "domain": domain,
        "business_name": (
            max(
                [seg for seg in urlparse(website_url).path.split("/") if len(seg) > 8 and "-" in seg],
                key=len,
                default=domain.split(".")[0],
            )
            .replace("-", " ")
            .title()
        ),
        "phone": "",
        "email": "",
        "address": "",
        "city": "",
        "description": "",
        "title": "",
        "error": None,
    }

    try:
        async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True, timeout=10.0) as client:
            resp = await client.get(website_url)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")

            # 1. Schema.org JSON-LD
            ld = _parse_json_ld(soup)
            for k in ("phone", "email", "address", "city", "description"):
                if ld.get(k):
                    result[k] = ld[k]

            # 2. Business Name
            og_site = soup.find("meta", property="og:site_name")
            og_title = soup.find("meta", property="og:title")
            title_tag = soup.title.string.strip() if soup.title and soup.title.string else ""
            h1_tag = soup.find("h1")
            h1_text = h1_tag.get_text(" ", strip=True) if h1_tag else ""
            meta_desc = soup.find("meta", attrs={"name": "description"})

            raw_name = (
                ld.get("name")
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
            text = soup.get_text(" ", strip=True)
            if not result["phone"]:
                phones = PHONE_RE.findall(text)
                if phones:
                    result["phone"] = phones[0].strip()
            if not result["email"]:
                emails = [e for e in EMAIL_RE.findall(text) if not e.endswith((".png", ".jpg", ".svg"))]
                if emails:
                    result["email"] = emails[0].strip()
            if not result["address"]:
                result["address"] = _extract_address_from_soup(soup, text)

            # 3. Crawl /contact or /about if phone or address is still missing
            if not result["phone"] or not result["address"]:
                for path in ("/contact", "/contact-us", "/about"):
                    try:
                        sub = await client.get(urljoin(website_url, path), timeout=5.0)
                        if sub.status_code == 200:
                            sub_soup = BeautifulSoup(sub.text, "html.parser")
                            sub_ld = _parse_json_ld(sub_soup)
                            for k in ("phone", "email", "address", "city"):
                                if not result[k] and sub_ld.get(k):
                                    result[k] = sub_ld[k]
                            sub_text = sub_soup.get_text(" ", strip=True)
                            if not result["phone"]:
                                p = PHONE_RE.findall(sub_text)
                                if p:
                                    result["phone"] = p[0].strip()
                            if not result["email"]:
                                em = [e for e in EMAIL_RE.findall(sub_text) if not e.endswith((".png", ".jpg", ".svg"))]
                                if em:
                                    result["email"] = em[0].strip()
                            if not result["address"]:
                                result["address"] = _extract_address_from_soup(sub_soup, sub_text)
                            if result["phone"] and result["address"]:
                                break
                    except Exception:
                        continue
    except Exception as exc:
        result["error"] = str(exc)

    return result


async def search_directory(dir_domain: str, business_name: str, phone: str = "") -> str | None:
    """Search for an existing listing on dir_domain using Serper or DuckDuckGo fallback."""
    query = f'site:{dir_domain} "{business_name}"'
    serper_key = os.getenv("SERPER_API_KEY", "").strip()

    if serper_key:
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                r = await client.post(
                    "https://google.serper.dev/search",
                    headers={"X-API-KEY": serper_key, "Content-Type": "application/json"},
                    json={"q": query, "num": 3},
                )
                if r.status_code == 200:
                    for item in r.json().get("organic", []):
                        link = item.get("link", "")
                        if dir_domain in normalize_domain(link):
                            return link
        except Exception:
            pass

    try:
        ddg_url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
        async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True, timeout=8.0) as client:
            r = await client.get(ddg_url)
            if r.status_code == 200:
                soup = BeautifulSoup(r.text, "html.parser")
                for a in soup.select("a.result__a"):
                    href = a.get("href", "")
                    if dir_domain in href.lower():
                        return href
    except Exception:
        pass

    # Bing fallback for datacenter IPs where DuckDuckGo rate-limits
    try:
        bing_url = f"https://www.bing.com/search?q={quote_plus(query)}"
        async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True, timeout=8.0) as client:
            r = await client.get(bing_url)
            if r.status_code == 200:
                soup = BeautifulSoup(r.text, "html.parser")
                for a in soup.select("li.b_algo h2 a"):
                    href = a.get("href", "")
                    if dir_domain in normalize_domain(href):
                        return href
    except Exception:
        pass

    return None


async def audit_listing(directory: dict, ground_truth: dict) -> dict:
    """Audit a single directory for the target business and return a sheet-ready row."""
    dir_name = directory["name"]
    dir_url = directory["url"]
    dir_domain = normalize_domain(dir_url)
    signup_url = directory.get("signup_url", "")
    dir_type = directory.get("type", "Directory")

    preview_url = await search_directory(
        dir_domain,
        ground_truth["business_name"],
        ground_truth.get("phone", ""),
    )

    if not preview_url:
        note_parts = [f"Type: {dir_type}."]
        if signup_url:
            note_parts.append(f"Submit/Signup: {signup_url}")
        else:
            note_parts.append("No listing found; check site for submission or contact email.")
        return {
            "site_name": dir_name,
            "site_url": dir_url,
            "preview_url": "",
            "signup_url": signup_url,
            "outreach_status": "Paid listing" if "paid" in dir_type.lower() else "AM Approved",
            "outreach_notes": " ".join(note_parts),
            "am_review_status": "Pending",
        }

    issues = []
    try:
        async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True, timeout=8.0) as client:
            r = await client.get(preview_url)
            if r.status_code >= 400:
                issues.append(f"Preview URL returned HTTP {r.status_code}")
            else:
                page_text = r.text.lower()
                biz_words = [w for w in ground_truth["business_name"].lower().split() if len(w) > 2]
                gt_phone = normalize_phone(ground_truth.get("phone", ""))
                phone_match = bool(gt_phone and gt_phone in re.sub(r"\D", "", page_text))
                name_hits = sum(1 for w in biz_words[:4] if w in page_text)
                # Reject false-positive Preview URLs that don't actually match this business
                if biz_words and name_hits == 0 and not phone_match:
                    return {
                        "site_name": dir_name,
                        "site_url": dir_url,
                        "preview_url": "",
                        "signup_url": signup_url,
                        "outreach_status": "Paid listing" if "paid" in dir_type.lower() else "AM Approved",
                        "outreach_notes": f"Type: {dir_type}. No verified listing found (filtered unrelated result)." + (f" Submit/Signup: {signup_url}" if signup_url else ""),
                        "am_review_status": "Not started",
                    }
                if biz_words and name_hits < min(2, len(biz_words)):
                    issues.append("Partial business name match — verify listing title")

                target_domain = ground_truth["domain"]
                if target_domain and target_domain not in page_text:
                    issues.append(f"Official website ({target_domain}) not linked/found")

                gt_phone = normalize_phone(ground_truth.get("phone", ""))
                if gt_phone and gt_phone not in re.sub(r"\D", "", page_text):
                    issues.append(f"Phone ({ground_truth['phone']}) not found or mismatched")
    except Exception as exc:
        issues.append(f"Could not verify listing page ({type(exc).__name__})")

    if issues:
        return {
            "site_name": dir_name,
            "site_url": dir_url,
            "preview_url": preview_url,
            "signup_url": signup_url,
            "outreach_status": "Exist with Error",
            "outreach_notes": "; ".join(issues),
            "am_review_status": "Needs Update",
        }

    return {
        "site_name": dir_name,
        "site_url": dir_url,
        "preview_url": preview_url,
        "signup_url": signup_url,
        "outreach_status": "Already Exist",
        "outreach_notes": "Verified: Name, website, and contact details match.",
        "am_review_status": "Approved",
    }
