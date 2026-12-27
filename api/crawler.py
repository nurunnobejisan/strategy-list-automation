from __future__ import annotations

"""Full-website crawling engine with robots.txt, sitemap discovery, and page classification."""

import asyncio
import re
import time
from collections import deque
from urllib.parse import parse_qs, urlencode, urljoin, urlparse, urlunparse
import httpx
from bs4 import BeautifulSoup

from api.audit_engine import HEADERS, TIMEOUT, normalize_domain
from api.security import validate_public_url

TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "fbclid", "gclid", "mc_cid", "mc_eid", "ref", "source",
}

SKIP_EXTENSIONS = (
    ".pdf", ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".ico",
    ".css", ".js", ".xml", ".zip", ".mp4", ".mp3", ".woff", ".woff2",
)

CLASSIFICATION_RULES: list[tuple[str, re.Pattern]] = [
    ("About", re.compile(r"/(?:about|about-us|who-we-are|our-story|company)(?:/|$)", re.I)),
    ("Contact", re.compile(r"/(?:contact|contact-us|get-in-touch|support)(?:/|$)", re.I)),
    ("Location", re.compile(r"/(?:location|locations|branches|offices|stores|find-us)(?:/|$)", re.I)),
    ("Service", re.compile(r"/(?:service|services|solutions|capabilities)(?:/|$)", re.I)),
    ("Product", re.compile(r"/(?:product|products|shop|catalog|menu)(?:/|$)", re.I)),
    ("Pricing", re.compile(r"/(?:pricing|plans|packages|rates)(?:/|$)", re.I)),
    ("Team", re.compile(r"/(?:team|leadership|people|staff|founders)(?:/|$)", re.I)),
    ("FAQ", re.compile(r"/(?:faq|faqs|help|questions)(?:/|$)", re.I)),
    ("Article", re.compile(r"/(?:blog|news|article|articles|press|insights|resources)(?:/|$)", re.I)),
    ("Legal", re.compile(r"/(?:privacy|terms|legal|cookie-policy|disclaimer)(?:/|$)", re.I)),
]


def normalize_crawl_url(url: str) -> str:
    """Normalize URL by stripping fragments, tracking query params, and trailing slashes."""
    parsed = urlparse(url.strip())
    qs = parse_qs(parsed.query, keep_blank_values=False)
    filtered_qs = {k: v for k, v in qs.items() if k.lower() not in TRACKING_PARAMS}
    new_query = urlencode(sorted(filtered_qs.items()), doseq=True)
    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), path, "", new_query, ""))


def classify_page(url: str, title: str = "") -> str:
    """Classify a crawled page by URL path and title."""
    parsed = urlparse(url)
    if parsed.path in ("", "/"):
        return "Homepage"
    for label, pattern in CLASSIFICATION_RULES:
        if pattern.search(parsed.path):
            return label
    t = title.lower()
    if "about" in t:
        return "About"
    if "contact" in t:
        return "Contact"
    if "pricing" in t:
        return "Pricing"
    return "Other"


def parse_robots_txt(text: str) -> tuple[list[str], list[str]]:
    """Return (disallowed_paths, sitemap_urls) from robots.txt."""
    disallowed: list[str] = []
    sitemaps: list[str] = []
    in_wildcard = False
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, val = [p.strip() for p in line.split(":", 1)]
        kl = key.lower()
        if kl == "user-agent":
            in_wildcard = val == "*"
        elif kl == "disallow" and in_wildcard and val:
            disallowed.append(val)
        elif kl == "sitemap" and val:
            sitemaps.append(val)
    return disallowed, sitemaps


def _is_disallowed(path: str, disallowed: list[str]) -> bool:
    return any(path.startswith(d) for d in disallowed if d)


async def crawl_website(
    start_url: str,
    max_depth: int = 2,
    max_urls: int = 25,
    client: httpx.AsyncClient | None = None,
) -> dict:
    """Crawl a website with robots.txt, sitemap discovery, and page classification."""
    ok, reason = validate_public_url(start_url)
    if not ok:
        return {"error": reason, "start_url": start_url, "pages": [], "stats": {"discovered": 0, "crawled": 0, "failed": 0}}

    t0 = time.monotonic()
    norm_start = normalize_crawl_url(start_url)
    root_domain = normalize_domain(norm_start)

    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(headers=HEADERS, follow_redirects=True, timeout=TIMEOUT)

    disallowed: list[str] = []
    sitemap_urls: list[str] = []
    visited: set[str] = set()
    queue: deque[tuple[str, int]] = deque([(norm_start, 0)])
    pages: list[dict] = []
    failed: list[dict] = []
    blocked_count = 0

    try:
        # 1. Fetch robots.txt
        parsed_root = urlparse(norm_start)
        robots_url = f"{parsed_root.scheme}://{parsed_root.netloc}/robots.txt"
        try:
            rr = await client.get(robots_url)
            if rr.status_code == 200:
                disallowed, sitemap_urls = parse_robots_txt(rr.text)
        except Exception:
            pass

        # 2. Seed from sitemap.xml if available
        if not sitemap_urls:
            sitemap_urls = [f"{parsed_root.scheme}://{parsed_root.netloc}/sitemap.xml"]
        for sm_url in sitemap_urls[:2]:
            try:
                sr = await client.get(sm_url)
                if sr.status_code == 200 and "<loc>" in sr.text:
                    locs = re.findall(r"<loc>\s*(https?://[^<\s]+)\s*</loc>", sr.text, re.I)
                    for loc in locs[:max_urls]:
                        nloc = normalize_crawl_url(loc)
                        if normalize_domain(nloc) == root_domain and nloc not in visited:
                            queue.append((nloc, 1))
            except Exception:
                pass

        # 3. BFS crawl with concurrency semaphore
        sem = asyncio.Semaphore(5)

        async def _fetch_page(url: str, depth: int):
            async with sem:
                try:
                    r = await client.get(url)
                    return url, depth, r, None
                except Exception as exc:
                    return url, depth, None, str(exc)

        while queue and (len(pages) + len(failed)) < max_urls:
            batch: list[tuple[str, int]] = []
            while queue and len(batch) < 5 and (len(pages) + len(failed) + len(batch)) < max_urls:
                u, d = queue.popleft()
                if u in visited or d > max_depth:
                    continue
                if _is_disallowed(urlparse(u).path, disallowed):
                    blocked_count += 1
                    continue
                if urlparse(u).path.lower().endswith(SKIP_EXTENSIONS):
                    continue
                visited.add(u)
                batch.append((u, d))

            if not batch:
                continue

            results = await asyncio.gather(*[_fetch_page(u, d) for u, d in batch])
            for url, depth, resp, err in results:
                if err or resp is None or resp.status_code >= 400:
                    failed.append({
                        "url": url,
                        "status_code": resp.status_code if resp else None,
                        "error": err or f"HTTP {resp.status_code}",
                    })
                    continue

                soup = BeautifulSoup(resp.text, "html.parser")
                title = soup.title.get_text(" ", strip=True) if soup.title else ""
                classification = classify_page(str(resp.url), title)
                pages.append({
                    "url": str(resp.url),
                    "depth": depth,
                    "status_code": resp.status_code,
                    "title": title,
                    "classification": classification,
                })

                if depth < max_depth:
                    for a in soup.find_all("a", href=True):
                        nxt = normalize_crawl_url(urljoin(str(resp.url), a["href"]))
                        if normalize_domain(nxt) == root_domain and nxt not in visited:
                            queue.append((nxt, depth + 1))
    finally:
        if own_client:
            await client.aclose()

    return {
        "start_url": norm_start,
        "domain": root_domain,
        "pages": pages,
        "failed_urls": failed,
        "stats": {
            "discovered": len(visited) + len(queue),
            "crawled": len(pages),
            "failed": len(failed),
            "blocked_by_robots": blocked_count,
            "sitemaps_found": len(sitemap_urls),
            "elapsed_ms": int((time.monotonic() - t0) * 1000),
        },
    }
