import io
import openpyxl
from fastapi.testclient import TestClient

from api.discovery_engine import classify_discovered_domain
from api.competitor_engine import _priority_for_gap, _cost_effort_for_category
from api.index import app


def test_classify_discovered_domain():
    assert classify_discovered_domain("visitmusiccity.com") == "CVB / Tourism"
    assert classify_discovered_domain("explorethegulch.com") == "Neighborhood Portal"
    assert classify_discovered_domain("kayak.com") == "OTA / Booking"
    assert classify_discovered_domain("nashvillescene.com") == "Local Media / Guide"


def test_competitor_priority_and_cost():
    assert _priority_for_gap(2, "OTA / Booking") == "1 (High)"
    assert _priority_for_gap(1, "CVB / Tourism") == "1 (High)"
    assert _priority_for_gap(1, "Directory – Weddings") == "2 (Medium)"
    assert _cost_effort_for_category("CVB / Tourism") == "Paid Membership / Medium"


def test_export_xlsx_two_sheets():
    client = TestClient(app)
    res = client.post("/api/export/xlsx", json={
        "rows": [{"site_name": "Yelp", "site_url": "https://yelp.com", "domain_authority": 94, "preview_url": "https://yelp.com/biz/test", "am_review_status": "Approved", "outreach_status": "Already Exist", "outreach_notes": "Verified"}],
        "competitor_rows": [{"Priority": "1 (High)", "Domain": "visitmusiccity.com", "Authority Score": "N/A", "Competitors linking (# links)": "Thompson Nashville (1 links)", "Category": "CVB / Tourism", "Why it's relevant": "Local CVB", "How to get the link": "Submit", "Cost / effort": "Paid Membership / Medium"}],
    })
    assert res.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(res.content))
    assert wb.sheetnames == ["Strategy List", "Competitors Already Listed Here", "Website & SEO Audit", "Outreach Scripts", "90-Day Roadmap"]
    assert wb["Strategy List"].cell(2, 1).value == "Yelp"
    assert wb["Competitors Already Listed Here"].cell(2, 2).value == "visitmusiccity.com"
