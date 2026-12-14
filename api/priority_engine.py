"""Weighted Citation Priority Scoring Engine (0-100) for Strategy List Automation v7.0."""

from __future__ import annotations


def _detect_vertical(ground_truth: dict, target_vertical: str) -> str:
    if target_vertical and target_vertical != "auto":
        return target_vertical.lower()
    text = f"{ground_truth.get('business_name', '')} {ground_truth.get('description', '')}".lower()
    if any(k in text for k in ("hotel", "resort", "inn", "suites", "lodging", "spa")):
        return "hotels"
    if any(k in text for k in ("wedding", "event", "catering", "venue", "banquet")):
        return "events"
    return "local"


def compute_row_priority(row: dict, ground_truth: dict, target_vertical: str = "auto") -> dict:
    """Return deterministic 0-100 priority_score, priority_tier, action_bucket, and priority_reason."""
    status = row.get("outreach_status", "")
    if status == "Already Exist":
        return {
            "priority_score": 0,
            "priority_tier": "P4 Low",
            "action_bucket": "standard_backlog",
            "priority_reason": "Verified active listing (0 pts)",
        }

    da_raw = row.get("domain_authority")
    da = float(da_raw) if isinstance(da_raw, (int, float)) or (isinstance(da_raw, str) and da_raw.isdigit()) else 35.0
    da_pts = round(min(max(da, 0.0), 100.0) / 100.0 * 35)

    notes = (row.get("outreach_notes") or "").lower()
    is_high_sev_error = status == "Exist with Error" and any(k in notes for k in ("website", "url", "phone", "soft-404", "http"))
    if is_high_sev_error:
        action_pts = 30
    elif status in ("AM Approved", "Opportunity"):
        action_pts = 24
    elif status == "Exist with Error":
        action_pts = 18
    else:
        action_pts = 14  # Paid listing / gated

    vert = _detect_vertical(ground_truth, target_vertical)
    row_text = f"{row.get('site_name', '')} {notes}".lower()
    if vert == "hotels" and any(k in row_text for k in ("hotel", "travel", "resort", "hospitality", "booking")):
        vert_pts = 20
    elif vert == "events" and any(k in row_text for k in ("wedding", "event", "venue", "meeting")):
        vert_pts = 20
    elif any(k in row_text for k in ("directory", "local", "business", "maps")):
        vert_pts = 12
    else:
        vert_pts = 5

    comp_pts = 15 if row.get("competitor_gap") else 0
    score = min(100, da_pts + action_pts + vert_pts + comp_pts)
    tier = "P1 Critical" if score >= 75 else "P2 High" if score >= 55 else "P3 Medium" if score >= 35 else "P4 Low"

    if is_high_sev_error and da >= 40:
        bucket = "critical_nap_fix"
    elif row.get("competitor_gap") and status != "Exist with Error":
        bucket = "competitor_gap_win"
    elif status in ("AM Approved", "Paid listing", "Opportunity") and da >= 50 and vert_pts >= 12:
        bucket = "quick_win_opportunity"
    else:
        bucket = "standard_backlog"

    reason = f"DA +{da_pts} | Action +{action_pts} | Vertical +{vert_pts} | Competitor +{comp_pts}"
    return {
        "priority_score": score,
        "priority_tier": tier,
        "action_bucket": bucket,
        "priority_reason": reason,
    }
