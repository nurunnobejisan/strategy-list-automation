"""Deterministic Audit Snapshot Diff Engine for Strategy List Automation v5.0."""

from __future__ import annotations

from api.audit_engine import normalize_domain


def _is_opp(status: str) -> bool:
    return status in ("AM Approved", "Paid listing", "Opportunity")


def compare_snapshots(baseline: dict, current: dict) -> dict:
    """Compare two audit snapshots and classify all directory changes."""
    base_rows = {normalize_domain(r.get("site_url", "")): r for r in baseline.get("results", []) if r.get("site_url")}
    curr_rows = {normalize_domain(r.get("site_url", "")): r for r in current.get("results", []) if r.get("site_url")}

    new_listings = 0
    errors_fixed = 0
    new_errors = 0
    url_changed = 0
    unchanged = 0
    changes: list[dict] = []

    for dom, curr in curr_rows.items():
        prev = base_rows.get(dom)
        if not prev:
            continue
        p_st = prev.get("outreach_status", "")
        c_st = curr.get("outreach_status", "")
        p_url = (prev.get("preview_url") or "").strip()
        c_url = (curr.get("preview_url") or "").strip()

        change_type = None
        if _is_opp(p_st) and c_st == "Already Exist":
            change_type = "new_listings_acquired"
            new_listings += 1
        elif p_st == "Exist with Error" and c_st == "Already Exist":
            change_type = "errors_fixed"
            errors_fixed += 1
        elif p_st == "Already Exist" and (c_st == "Exist with Error" or _is_opp(c_st)):
            change_type = "new_errors_detected"
            new_errors += 1
        elif p_st == c_st and p_url != c_url and (p_url or c_url):
            change_type = "preview_url_changed"
            url_changed += 1

        if change_type:
            changes.append({
                "site_name": curr.get("site_name", ""),
                "site_url": curr.get("site_url", ""),
                "domain_authority": curr.get("domain_authority", ""),
                "previous_status": p_st,
                "current_status": c_st,
                "previous_preview_url": p_url,
                "current_preview_url": c_url,
                "change_type": change_type,
                "diff_badge": f"{p_st} -> {c_st}",
                "outreach_notes": curr.get("outreach_notes", ""),
            })
        else:
            unchanged += 1

    b_score = (baseline.get("nap_score") or {}).get("score")
    c_score = (current.get("nap_score") or {}).get("score")
    delta = (c_score - b_score) if (b_score is not None and c_score is not None) else None

    return {
        "new_listings_acquired": new_listings,
        "errors_fixed": errors_fixed,
        "new_errors_detected": new_errors,
        "preview_url_changed": url_changed,
        "nap_score_delta": delta,
        "unchanged_count": unchanged,
        "changes": changes,
    }
