from __future__ import annotations

"""90-Day Citation & Local SEO Execution Roadmap Generator (Sheet 5)."""


def build_90_day_roadmap(
    ground_truth: dict,
    rows: list[dict] | None = None,
    competitor_rows: list[dict] | None = None,
    seo_audit: dict | None = None,
) -> list[dict]:
    """Generate a prioritized 3-month execution roadmap from actual audit findings."""
    roadmap: list[dict] = []
    rows = rows or []
    competitor_rows = competitor_rows or []

    # Month 1: Foundation, Schema, & NAP Error Fixes
    for rec in (seo_audit or {}).get("recommendations", [])[:4]:
        roadmap.append({
            "Month / Sprint": "Month 1 (Foundation)",
            "Action Item": rec.get("issue", "Fix SEO issue"),
            "Target Domain / Page": ground_truth.get("website_url", ""),
            "Category": "Technical & Schema",
            "Priority": rec.get("priority", "P1"),
            "Expected Impact": rec.get("impact", "High"),
            "Owner": "SEO Specialist",
            "Status": "To Do",
        })

    for r in rows:
        if r.get("outreach_status") == "Exist with Error":
            roadmap.append({
                "Month / Sprint": "Month 1 (NAP Cleanup)",
                "Action Item": f"Fix listing: {r.get('outreach_notes', 'Update NAP')}",
                "Target Domain / Page": r.get("preview_url") or r.get("site_url", ""),
                "Category": "Citation Cleanup",
                "Priority": "P0",
                "Expected Impact": "High",
                "Owner": "Citation Team",
                "Status": "To Do",
            })

    # Month 2: Vertical & Competitor Gap Expansion
    for r in rows:
        if r.get("outreach_status") in ("Opportunity", "AM Approved"):
            roadmap.append({
                "Month / Sprint": "Month 2 (Expansion)",
                "Action Item": f"Submit new listing on {r.get('site_name', '')}",
                "Target Domain / Page": r.get("signup_url") or r.get("site_url", ""),
                "Category": "New Citation",
                "Priority": "P1",
                "Expected Impact": "Medium",
                "Owner": "Outreach Team",
                "Status": "To Do",
            })

    # Month 3: Editorial PR & High-Priority Competitor Gaps
    for c in competitor_rows[:10]:
        roadmap.append({
            "Month / Sprint": "Month 3 (Authority & PR)",
            "Action Item": c.get("How to get the link", "Outreach"),
            "Target Domain / Page": c.get("Domain", ""),
            "Category": c.get("Category", "Competitor Gap"),
            "Priority": c.get("Priority", "2 (Medium)"),
            "Expected Impact": "High",
            "Owner": "Digital PR",
            "Status": "To Do",
        })

    return roadmap
