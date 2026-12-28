from __future__ import annotations

"""Automated Competitor Citation Gap & Outreach Playbook (Sheet 2)."""

import httpx
from urllib.parse import urlparse

from api.audit_engine import HEADERS, TIMEOUT, _run_search_query, normalize_domain
from api.discovery_engine import classify_discovered_domain


def _priority_for_gap(link_count: int, category: str) -> str:
    if link_count >= 2 or category in ("CVB / Tourism", "Neighborhood Portal", "Local Media / Guide"):
        return "1 (High)"
    if category in ("OTA / Booking", "Directory – Meetings & Events", "Directory – Weddings", "Hospitality Trade"):
        return "2 (Medium)"
    return "3 (Supporting)"


def _cost_effort_for_category(category: str) -> str:
    if category in ("CVB / Tourism", "Directory – Meetings & Events"):
        return "Paid Membership / Medium"
    if category in ("Local Media / Guide", "Hospitality Trade"):
        return "Earned PR / Medium"
    return "Free / Low"


async def build_competitor_gap_playbook(
    ground_truth: dict,
    competitors: list[str] | None = None,
    client: httpx.AsyncClient | None = None,
) -> list[dict]:
    """Build Sheet 2 ('Competitors Already Listed Here') rows from competitor searches."""
    city = (ground_truth.get("city") or "").strip()
    brand = (ground_truth.get("business_name") or "").strip()
    target_domain = (ground_truth.get("domain") or "").strip().lower()

    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(headers=HEADERS, follow_redirects=True, timeout=TIMEOUT)

    try:
        comp_names = [c.strip() for c in (competitors or []) if c and c.strip()]
        if not comp_names and city:
            auto_cands = await _run_search_query(client, f"best hotels in {city}")
            for c in auto_cands[:3]:
                t = (c.get("title") or "").split(" - ")[0].split(" | ")[0].strip()
                if t and brand.lower() not in t.lower():
                    comp_names.append(t[:45])

        domain_hits: dict[str, dict] = {}
        for comp in comp_names[:4]:
            q = f'"{comp}" "{city}"' if city else f'"{comp}"'
            cands = await _run_search_query(client, q)
            for c in cands:
                url = c.get("url", "")
                if not url:
                    continue
                dom = normalize_domain(url)
                if not dom or dom == target_domain:
                    continue
                entry = domain_hits.setdefault(dom, {
                    "domain": dom,
                    "title": c.get("title", ""),
                    "competitors": set(),
                    "sample_urls": [],
                })
                entry["competitors"].add(comp)
                if url not in entry["sample_urls"]:
                    entry["sample_urls"].append(url)

        rows: list[dict] = []
        for dom, info in domain_hits.items():
            comp_list = sorted(info["competitors"])
            cat = classify_discovered_domain(dom, info["title"])
            prio = _priority_for_gap(len(comp_list), cat)
            rows.append({
                "Priority": prio,
                "Domain": dom,
                "Authority Score": "N/A",
                "Competitors linking (# links)": f"{', '.join(comp_list)} ({len(info['sample_urls'])} links)",
                "Category": cat,
                "Why it's relevant": f"Lists {', '.join(comp_list)} in {city or 'target market'}; missing/under-represented for {brand or target_domain}.",
                "How to get the link": f"Submit or request partner listing on https://{dom}/ (sample: {info['sample_urls'][0]})",
                "Cost / effort": _cost_effort_for_category(cat),
            })

        rows.sort(key=lambda r: r["Priority"])
        return rows
    finally:
        if own_client:
            await client.aclose()
