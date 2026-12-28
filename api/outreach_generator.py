from __future__ import annotations

"""Automated Outreach Pitch Generator & NAP Submission Packet."""


def generate_outreach_packet(ground_truth: dict, row: dict) -> dict:
    """Generate a ready-to-send NAP submission packet and outreach/correction email."""
    biz = ground_truth.get("business_name") or ground_truth.get("domain") or "Our Business"
    url = ground_truth.get("website_url") or ""
    phone = ground_truth.get("phone") or "N/A"
    address = ground_truth.get("address") or "N/A"
    city = ground_truth.get("city") or ""
    desc = (ground_truth.get("description") or f"{biz} located in {city}.").strip()

    site_name = row.get("site_name") or row.get("Domain") or "Directory"
    status = row.get("outreach_status") or "Opportunity"
    preview_url = row.get("preview_url") or ""
    notes = row.get("outreach_notes") or row.get("How to get the link") or ""

    nap_packet = {
        "Business Name": biz,
        "Official Website": url,
        "Phone": phone,
        "Address": address,
        "City": city,
        "Short Description (150 chars)": desc[:150],
    }

    if status == "Exist with Error":
        subject = f"Listing Update Request for {biz} on {site_name}"
        body = (
            f"Hi {site_name} Team,\n\n"
            f"We noticed our business listing for {biz} ({preview_url or row.get('site_url', '')}) "
            f"needs a quick accuracy update ({notes}).\n\n"
            f"Please update the profile with our verified details:\n"
            f"- Name: {biz}\n"
            f"- Website: {url}\n"
            f"- Phone: {phone}\n"
            f"- Address: {address}\n\n"
            f"Thank you for keeping your directory accurate!\nBest regards,\n{biz} Team"
        )
    else:
        subject = f"New Business Listing / Partner Inquiry: {biz} ({city})"
        body = (
            f"Hi {site_name} Team,\n\n"
            f"We would love to have {biz} ({url}) included in {site_name} for visitors looking in {city or 'the area'}.\n\n"
            f"Verified Business Details:\n"
            f"- Name: {biz}\n"
            f"- Website: {url}\n"
            f"- Phone: {phone}\n"
            f"- Address: {address}\n"
            f"- Overview: {desc[:200]}\n\n"
            f"Please let us know if you need any additional assets or information.\nBest regards,\n{biz} Team"
        )

    return {
        "site_name": site_name,
        "status": status,
        "nap_packet": nap_packet,
        "email_subject": subject,
        "email_body": body,
    }
