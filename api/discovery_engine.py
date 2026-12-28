from __future__ import annotations

"""Hyper-local, niche & editorial directory discovery engine."""

import httpx
from urllib.parse import urlparse

from api.audit_engine import HEADERS, TIMEOUT, _run_search_query, normalize_domain


CATEGORY_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("CVB / Tourism", ("visit", "cvb", "tourism", "vacation", "chamber")),
    ("Neighborhood Portal", ("gulch", "downtown", "neighborhood", "district", "explore")),
    ("OTA / Booking", ("kayak", "travelocity", "expedia", "booking", "hotels.com", "lastminute", "tripadvisor")),
    ("Directory – Weddings", ("wedding", "knot", "zola", "herecomestheguide", "partyslate")),
    ("Directory – Pet-Friendly", ("pet", "fido", "dog", "paws")),
    ("Directory – Meetings & Events", ("meeting", "event", "cvent", "conventionsouth", "venue")),
    ("Hospitality Trade", ("hospitality", "hotel-online", "lodging")),
]


def classify_discovered_domain(domain: str, title: str = "") -> str:
    """Classify a discovered domain into an agency directory category."""
    hay = f"{domain} {title}".lower()
    for cat, keywords in CATEGORY_RULES:
        if any(k in hay for k in keywords):
            return cat
    return "Local Media / Guide"


async def discover_local_directories(
    ground_truth: dict,
    existing_domains: set[str] | None = None,
    max_results: int = 20,
    client: httpx.AsyncClient | None = None,
) -> list[dict]:
    """Discover hyper-local, CVB, neighborhood, and niche directories for a business."""
    existing = {d.lower().lstrip("www.") for d in (existing_domains or set())}
    brand = (ground_truth.get("business_name") or "").strip()
    city = (ground_truth.get("city") or "").strip()
    target_domain = (ground_truth.get("domain") or "").strip().lower()
    if target_domain:
        existing.add(target_domain)

    queries: list[str] = []
    if brand and city:
        queries.append(f'"{brand}" "{city}"')
    elif brand:
        queries.append(f'"{brand}" directory')
    if city:
        queries.append(f'"{city}" hotels directory OR guide')
        queries.append(f'"{city}" convention visitors bureau OR chamber of commerce')

    if not queries:
        return []

    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(headers=HEADERS, follow_redirects=True, timeout=TIMEOUT)

    discovered: list[dict] = []
    seen: set[str] = set(existing)

    try:
        for q in queries[:3]:
            cands = await _run_search_query(client, q)
            for c in cands:
                url = c.get("url", "")
                if not url:
                    continue
                dom = normalize_domain(url)
                if not dom or dom in seen:
                    continue
                seen.add(dom)
                parsed = urlparse(url)
                root_url = f"{parsed.scheme or 'https'}://{parsed.netloc}/"
                title = c.get("title", "") or dom
                cat = classify_discovered_domain(dom, title)
                discovered.append({
                    "name": title.split(" - ")[0].split(" | ")[0][:50],
                    "url": root_url,
                    "domain": dom,
                    "category": cat,
                    "preview_url": url,
                    "signup_url": "",
                    "type": cat,
                    "discovery_source": "dynamic_search",
                })
                if len(discovered) >= max_results:
                    return discovered
    finally:
        if own_client:
            await client.aclose()

    return discovered
