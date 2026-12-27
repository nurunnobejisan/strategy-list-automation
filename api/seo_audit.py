from __future__ import annotations

"""Deterministic Local SEO & GEO (AI Search Readiness) Audit Engine."""


def evaluate_local_seo_and_geo(
    ground_truth: dict,
    crawl_result: dict | None = None,
    nap_score: dict | None = None,
    rows: list[dict] | None = None,
) -> dict:
    """Evaluate Local SEO & GEO readiness from actual extracted evidence."""
    pages = (crawl_result or {}).get("pages", [])
    classifications = {p.get("classification") for p in pages}
    rows = rows or []

    checks = {
        "has_business_name": bool(ground_truth.get("business_name")),
        "has_phone": bool(ground_truth.get("phone")),
        "has_address": bool(ground_truth.get("address")),
        "has_email": bool(ground_truth.get("email")),
        "has_description": bool(ground_truth.get("description")),
        "has_about_page": "About" in classifications,
        "has_contact_page": "Contact" in classifications,
        "has_location_page": "Location" in classifications,
        "has_service_or_product_page": bool({"Service", "Product"} & classifications),
        "has_faq_page": "FAQ" in classifications,
    }

    verified_citations = sum(1 for r in rows if r.get("outreach_status") == "Already Exist")
    inconsistent_citations = sum(1 for r in rows if r.get("outreach_status") == "Exist with Error")
    opportunities = sum(1 for r in rows if r.get("outreach_status") in ("AM Approved", "Paid listing"))

    recommendations: list[dict] = []
    if not checks["has_phone"]:
        recommendations.append({
            "issue": "Missing primary phone number",
            "evidence": f"No phone extracted from {ground_truth.get('website_url', 'website')}",
            "impact": "High",
            "priority": "P0",
            "action": "Publish a crawlable tel: phone number on the homepage and contact page.",
            "effort": "Low",
        })
    if not checks["has_address"]:
        recommendations.append({
            "issue": "Missing physical address",
            "evidence": f"No street address extracted from {ground_truth.get('website_url', 'website')}",
            "impact": "High",
            "priority": "P0",
            "action": "Add full street address with postal code and LocalBusiness JSON-LD.",
            "effort": "Low",
        })
    if inconsistent_citations > 0:
        recommendations.append({
            "issue": f"{inconsistent_citations} inconsistent directory citations",
            "evidence": f"{inconsistent_citations} listings marked 'Exist with Error'",
            "impact": "High",
            "priority": "P1",
            "action": "Update mismatched NAP fields (name, phone, website link) on flagged directories.",
            "effort": "Medium",
        })
    if pages and not checks["has_location_page"]:
        recommendations.append({
            "issue": "No dedicated location page detected",
            "evidence": f"Crawled {len(pages)} pages; none classified as Location",
            "impact": "Medium",
            "priority": "P2",
            "action": "Create dedicated location landing pages with local NAP and embedded map.",
            "effort": "Medium",
        })
    if opportunities > 0:
        recommendations.append({
            "issue": f"{opportunities} unclaimed directory opportunities",
            "evidence": f"{opportunities} directories available for submission",
            "impact": "Medium",
            "priority": "P2",
            "action": "Submit verified business profile to top-priority industry and local directories.",
            "effort": "Medium",
        })

    passed = sum(1 for v in checks.values() if v)
    readiness_score = round((passed / len(checks)) * 100)

    return {
        "readiness_score": readiness_score,
        "checks": checks,
        "citation_summary": {
            "verified": verified_citations,
            "inconsistent": inconsistent_citations,
            "opportunities": opportunities,
            "nap_score": (nap_score or {}).get("score"),
        },
        "recommendations": recommendations,
        "measurement_note": "Scores reflect observed website crawl, structured data, and directory verification only.",
    }
