from fastapi.testclient import TestClient
from api.outreach_generator import generate_outreach_packet
from api.index import app


def test_generate_outreach_packet_correction():
    pkt = generate_outreach_packet(
        {"business_name": "Homewood Suites Nashville", "website_url": "https://hilton.com", "phone": "615-621-2599", "address": "610 Overton St, Nashville, TN", "city": "Nashville"},
        {"site_name": "Yelp", "outreach_status": "Exist with Error", "preview_url": "https://yelp.com/biz/1", "outreach_notes": "Missing website link"},
    )
    assert "Update Request" in pkt["email_subject"]
    assert "615-621-2599" in pkt["email_body"]
    assert pkt["nap_packet"]["Business Name"] == "Homewood Suites Nashville"


def test_api_outreach_draft():
    client = TestClient(app)
    res = client.post("/api/outreach/draft", json={
        "ground_truth": {"business_name": "Acme Co", "city": "Austin"},
        "row": {"site_name": "Visit Austin", "outreach_status": "Opportunity"},
    })
    assert res.status_code == 200
    assert "email_subject" in res.json()
    assert "email_body" in res.json()
