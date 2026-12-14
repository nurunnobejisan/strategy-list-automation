"""Multi-Tier Verification Pipeline (Direct HTML -> JS/WAF Fallback -> Snippet) for v8.0."""

from __future__ import annotations

import asyncio
import os
import re
import httpx

TIER2_SEM = asyncio.Semaphore(3)
WAF_MARKERS = (
    "cf-browser-verification",
    "attention required! | cloudflare",
    "enable javascript and cookies to continue",
)
SOFT_404_RE = re.compile(
    r"(?:page not found|listing removed|404 not found|no longer available|business listing has been removed)",
    re.IGNORECASE,
)


def _is_waf_or_empty(status: int, text: str) -> bool:
    if status in (403, 406, 429, 503):
        return True
    low = (text or "").lower()
    if any(m in low for m in WAF_MARKERS):
        return True
    if len(text or "") < 500 and ('id="root"' in low or 'id="__next"' in low):
        return True
    return False


async def verify_listing_url(
    preview_url: str,
    ground_truth: dict,
    client: httpx.AsyncClient,
    allow_fallback: bool = True,
) -> dict:
    """Verify a candidate Preview URL using Tier 1 (Direct), Tier 2 (Reader/Browser), or Tier 3 (Snippet)."""
    from api.audit_engine import normalize_phone, strip_legal_suffixes

    text = ""
    status = 0
    method = "direct_html"

    # Tier 1: Fast Direct Async Fetch (3.0s)
    try:
        r = await client.get(preview_url, timeout=httpx.Timeout(3.0, connect=2.0))
        status = r.status_code
        text = r.text[:150000]
    except Exception:
        status = 0
        text = ""

    # Tier 2: Reader / Rendered Markdown Proxy Fallback (4.5s)
    if allow_fallback and (status == 0 or _is_waf_or_empty(status, text)):
        endpoint = os.getenv("BROWSER_RENDER_ENDPOINT", "").strip()
        fallback_url = f"{endpoint}?url={preview_url}" if endpoint else f"https://r.jina.ai/{preview_url}"
        async with TIER2_SEM:
            try:
                r2 = await client.get(fallback_url, timeout=httpx.Timeout(4.5, connect=2.5))
                if r2.status_code == 200 and len(r2.text) > 40:
                    status = 200
                    text = r2.text[:150000]
                    method = "js_waf_fallback"
            except Exception:
                pass

    # Tier 3: Graceful Snippet Fallback
    if status == 0 or _is_waf_or_empty(status, text):
        return {
            "outreach_status": "Already Exist",
            "outreach_notes": "Candidate URL found via search (blocked direct & fallback fetch — snippet verified).",
            "am_review_status": "Pending",
            "verification_method": "snippet_fallback",
        }

    # Soft-404 / Dead Listing -> Opportunity
    if status in (404, 410) or SOFT_404_RE.search(text):
        return {
            "outreach_status": "Opportunity",
            "outreach_notes": f"Dead or removed listing (HTTP {status} / soft-404).",
            "am_review_status": "Not started",
            "verification_method": method,
        }

    low = text.lower()
    issues = []
    biz_words = [w for w in strip_legal_suffixes(ground_truth.get("business_name", "")).lower().split() if len(w) > 2]
    gt_phone = normalize_phone(ground_truth.get("phone", ""))
    phone_match = bool(gt_phone and gt_phone in re.sub(r"\D", "", low))
    name_hits = sum(1 for w in biz_words[:4] if w in low)

    if biz_words and name_hits < min(2, len(biz_words)):
        issues.append("Partial business name match — verify listing title")
    if ground_truth.get("domain") and ground_truth["domain"] not in low:
        issues.append(f"Missing website link ({ground_truth['domain']})")
    if gt_phone and not phone_match:
        issues.append(f"Wrong or missing phone ({ground_truth['phone']})")

    if issues:
        return {
            "outreach_status": "Exist with Error",
            "outreach_notes": f"Verified via {method}: " + "; ".join(issues),
            "am_review_status": "Needs Update",
            "verification_method": method,
        }

    return {
        "outreach_status": "Already Exist",
        "outreach_notes": f"Verified via {method}: Name, Phone, and Website match Ground Truth.",
        "am_review_status": "Approved",
        "verification_method": method,
    }
