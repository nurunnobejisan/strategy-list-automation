"""Tests for v7.0: Weighted Citation Priority Scoring Engine."""

import json
from fastapi.testclient import TestClient

from api.priority_engine import compute_row_priority
from api.index import app


def test_priority_already_exist_is_zero():
    gt = {"business_name": "Grand Hotel", "description": "Luxury hotel"}
    row = {"site_name": "Yellow Pages", "outreach_status": "Already Exist", "domain_authority": 80}
    res = compute_row_priority(row, gt)
    assert res["priority_score"] == 0
    assert res["priority_tier"] == "P4 Low"


def test_priority_critical_nap_fix_and_competitor_gap():
    gt = {"business_name": "Grand Hotel", "description": "Luxury hotel"}
    row = {
        "site_name": "HotelPlanner",
        "outreach_status": "Exist with Error",
        "outreach_notes": "Official website (grandhotel.com) not linked/found",
        "domain_authority": 60,
        "competitor_gap": True,
    }
    res = compute_row_priority(row, gt, target_vertical="hotels")
    assert res["priority_score"] >= 80
    assert res["priority_tier"] == "P1 Critical"
    assert res["action_bucket"] == "critical_nap_fix"


def test_priority_quick_win_opportunity():
    gt = {"business_name": "Grand Hotel", "description": "Luxury hotel"}
    row = {
        "site_name": "Oyster Travel",
        "outreach_status": "AM Approved",
        "outreach_notes": "Type: Travel Review.",
        "domain_authority": 70,
    }
    res = compute_row_priority(row, gt, target_vertical="hotels")
    assert res["action_bucket"] == "quick_win_opportunity"
    assert res["priority_score"] >= 60


def test_stream_includes_priority_fields(monkeypatch):
    async def fake_gt(url, known_domains=None):
        return {"website_url": url, "domain": "demo.com", "business_name": "Demo Hotel", "phone": "", "address": "", "outbound_matches": {}}

    async def fake_audit(client, d, gt, force_refresh=False):
        return {"site_name": d["name"], "site_url": d["url"], "preview_url": "", "signup_url": "", "outreach_status": "AM Approved", "outreach_notes": "Type: Hotel", "am_review_status": "Not started", "source": "search"}, False

    monkeypatch.setattr("api.index.extract_ground_truth", fake_gt)
    monkeypatch.setattr("api.index.audit_listing", fake_audit)

    tc = TestClient(app)
    res = tc.post("/api/audit/stream", json={"website_url": "https://demo.com", "target_vertical": "hotels", "directories": [{"name": "HotelDir", "url": "https://hoteldir.com"}]})
    events = [json.loads(line) for line in res.text.strip().splitlines() if line.strip()]
    row = events[1]["row"]
    assert "priority_score" in row
    assert "priority_tier" in row
    assert "action_bucket" in row
