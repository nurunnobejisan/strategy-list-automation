"""Tests for v4.0: NAP Consistency Score Engine and API integration."""

import json
from fastapi.testclient import TestClient

from api.audit_engine import compute_nap_consistency_score
from api.index import app


def test_nap_score_zero_active_listings():
    gt = {"business_name": "Demo Hotel", "domain": "demo.com", "phone": "317-555-0100", "address": "100 Main St"}
    rows = [{"outreach_status": "AM Approved", "outreach_notes": "Opportunity"}]
    res = compute_nap_consistency_score(gt, rows)
    assert res["score"] is None
    assert res["grade"] == "N/A"
    assert res["active_listings_count"] == 0


def test_nap_score_100_percent_match():
    gt = {"business_name": "Demo Hotel", "domain": "demo.com", "phone": "317-555-0100", "address": "100 Main St"}
    rows = [
        {"outreach_status": "Already Exist", "outreach_notes": "Verified active listing; NAP and website match ground truth."},
        {"outreach_status": "Already Exist", "outreach_notes": "Verified active listing; NAP and website match ground truth."},
    ]
    res = compute_nap_consistency_score(gt, rows)
    assert res["score"] == 100
    assert res["grade"] == "A"
    assert res["exact_match_count"] == 2


def test_nap_score_mixed_mismatches():
    gt = {"business_name": "Demo Hotel", "domain": "demo.com", "phone": "317-555-0100", "address": "100 Main St"}
    rows = [
        {"outreach_status": "Already Exist", "outreach_notes": "Verified active listing."},
        {"outreach_status": "Exist with Error", "outreach_notes": "Phone (317-555-0100) not found or mismatched"},
        {"outreach_status": "Exist with Error", "outreach_notes": "Official website (demo.com) not linked/found"},
    ]
    res = compute_nap_consistency_score(gt, rows)
    assert 60 <= res["score"] < 95
    assert res["error_count"] == 2
    assert len(res["top_issues"]) == 2


def test_stream_includes_nap_score(monkeypatch):
    async def fake_gt(url, known_domains=None):
        return {"website_url": url, "domain": "demo.com", "business_name": "Demo Hotel", "phone": "", "address": "", "outbound_matches": {}}

    async def fake_audit(client, d, gt, force_refresh=False):
        return {"site_name": d["name"], "site_url": d["url"], "preview_url": "https://d1.com/demo", "signup_url": "", "outreach_status": "Already Exist", "outreach_notes": "Verified", "am_review_status": "Approved", "source": "search"}, False

    monkeypatch.setattr("api.index.extract_ground_truth", fake_gt)
    monkeypatch.setattr("api.index.audit_listing", fake_audit)

    tc = TestClient(app)
    res = tc.post("/api/audit/stream", json={"website_url": "https://demo.com", "directories": [{"name": "D1", "url": "https://d1.com"}]})
    events = [json.loads(line) for line in res.text.strip().splitlines() if line.strip()]
    complete = events[-1]
    assert complete["type"] == "complete"
    assert complete["nap_score"]["score"] == 100
    assert complete["nap_score"]["grade"] == "A"
