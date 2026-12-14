"""Core Ground Truth Extraction, Directory Search, and Listing Audit Engine."""

import os
import re
from urllib.parse import urlparse, quote_plus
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


def normalize_domain(url: str) -> str:
    """Extract clean root domain without www."""
    parsed = urlparse(url if "://" in url else f"https://{url}")
    host = (parsed.netloc or parsed.path).lower().split(":")[0]
    return host.removeprefix("www.")


def normalize_phone(phone: str) -> str:
    """Keep only last 10 digits for comparison."""
    digits = re.sub(r"\D", "", phone or "")
    return digits[-10:] if len(digits) >= 10 else digits


async def extract_ground_truth(website_url: str) -> dict:
    """Fetch target business website and extract Name, Phone, Domain, and Title."""
    if not website_url.startswith(("http://", "https://")):
        website_url = f"https://{website_url}"

    domain = normalize_domain(website_url)
    result = {
        "website_url": website_url,
        "domain": domain,
        "business_name": domain.split(".")[0].replace("-", " ").title(),
        "phone": "",
        "title": "",
        "error": None,
    }

    try:
        async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True, timeout=12.0) as client:
            resp = await client.get(website_url)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")

            og_site = soup.find("meta", property="og:site_name")
            og_title = soup.find("meta", property="og:title")
            title_tag = soup.title.string.strip() if soup.title and soup.title.string else ""
            h1_tag = soup.find("h1")
            h1_text = h1_tag.get_text(" ", strip=True) if h1_tag else ""

            raw_name = (
                (og_site.get("content", "").strip() if og_site else "")
                or (og_title.get("content", "").strip() if og_title else "")
                or title_tag
                or h1_text
            )
            if raw_name:
                # Trim common separators like " | Official Site" or " - Home"
                clean_name = re.split(r"\s*[\|\-–—:]\s*", raw_name)[0].strip()
                if len(clean_name) >= 3:
                    result["business_name"] = clean_name

            result["title"] = title_tag
            text = soup.get_text(" ", strip=True)
            phones = PHONE_RE.findall(text)
            if phones:
                result["phone"] = phones[0].strip()
    except Exception as exc:
        result["error"] = str(exc)

    return result


async def search_directory(dir_domain: str, business_name: str, phone: str = "") -> str | None:
    """Search for an existing listing on dir_domain using Serper or DuckDuckGo fallback."""
    query = f'site:{dir_domain} "{business_name}"'
    serper_key = os.getenv("SERPER_API_KEY", "").strip()

    if serper_key:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.post(
                    "https://google.serper.dev/search",
                    headers={"X-API-KEY": serper_key, "Content-Type": "application/json"},
                    json={"q": query, "num": 3},
                )
                if r.status_code == 200:
                    organic = r.json().get("organic", [])
                    for item in organic:
                        link = item.get("link", "")
                        if dir_domain in normalize_domain(link):
                            return link
        except Exception:
            pass

    # DuckDuckGo HTML fallback (no API key required)
    try:
        ddg_url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
        async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True, timeout=10.0) as client:
            r = await client.get(ddg_url)
            if r.status_code == 200:
                soup = BeautifulSoup(r.text, "html.parser")
                for a in soup.select("a.result__a"):
                    href = a.get("href", "")
                    if dir_domain in href.lower():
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
            "outreach_status": "Opportunity",
            "outreach_notes": " ".join(note_parts),
            "am_review_status": "Pending",
        }

    # Fetch the preview URL to audit NAP & Website URL
    issues = []
    try:
        async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True, timeout=10.0) as client:
            r = await client.get(preview_url)
            if r.status_code >= 400:
                issues.append(f"Preview URL returned HTTP {r.status_code}")
            else:
                page_text = r.text.lower()
                biz_words = [w for w in ground_truth["business_name"].lower().split() if len(w) > 2]
                if biz_words and not any(w in page_text for w in biz_words[:2]):
                    issues.append("Business name mismatch or missing on listing")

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
            "outreach_status": "Exist with Error",
            "outreach_notes": "; ".join(issues),
            "am_review_status": "Needs Update",
        }

    return {
        "site_name": dir_name,
        "site_url": dir_url,
        "preview_url": preview_url,
        "outreach_status": "Already Exist",
        "outreach_notes": "Verified: Name, website, and contact details match.",
        "am_review_status": "Approved",
    }
