"""Tests for v5.0: Snapshot Diff Engine and /api/audit/diff endpoint."""

from fastapi.testclient import TestClient

from api.diff_engine import compare_snapshots
from api.index import app


def test_compare_snapshots_all_change_types():
    baseline = {
        "nap_score": {"score": 68},
        "results": [
            {"site_name": "Dir1", "site_url": "https://dir1.com", "outreach_status": "AM Approved", "preview_url": ""},
            {"site_name": "Dir2", "site_url": "https://dir2.com", "outreach_status": "Exist with Error", "preview_url": "https://dir2.com/old"},
            {"site_name": "Dir3", "site_url": "https://dir3.com", "outreach_status": "Already Exist", "preview_url": "https://dir3.com/ok"},
            {"site_name": "Dir4", "site_url": "https://dir4.com", "outreach_status": "Already Exist", "preview_url": "https://dir4.com/v1"},
            {"site_name": "Dir5", "site_url": "https://dir5.com", "outreach_status": "Already Exist", "preview_url": "https://dir5.com/same"},
        ],
    }
    current = {
        "nap_score": {"score": 89},
        "results": [
            {"site_name": "Dir1", "site_url": "https://dir1.com", "outreach_status": "Already Exist", "preview_url": "https://dir1.com/new"},
            {"site_name": "Dir2", "site_url": "https://dir2.com", "outreach_status": "Already Exist", "preview_url": "https://dir2.com/old"},
            {"site_name": "Dir3", "site_url": "https://dir3.com", "outreach_status": "Exist with Error", "preview_url": "https://dir3.com/ok"},
            {"site_name": "Dir4", "site_url": "https://dir4.com", "outreach_status": "Already Exist", "preview_url": "https://dir4.com/v2"},
            {"site_name": "Dir5", "site_url": "https://dir5.com", "outreach_status": "Already Exist", "preview_url": "https://dir5.com/same"},
        ],
    }
    diff = compare_snapshots(baseline, current)
    assert diff["new_listings_acquired"] == 1
    assert diff["errors_fixed"] == 1
    assert diff["new_errors_detected"] == 1
    assert diff["preview_url_changed"] == 1
    assert diff["unchanged_count"] == 1
    assert diff["nap_score_delta"] == 21
    assert len(diff["changes"]) == 4


def test_audit_diff_endpoint():
    tc = TestClient(app)
    res = tc.post("/api/audit/diff", json={
        "baseline_snapshot": {"nap_score": {"score": 70}, "results": [{"site_name": "A", "site_url": "https://a.com", "outreach_status": "AM Approved", "preview_url": ""}]},
        "current_snapshot": {"nap_score": {"score": 90}, "results": [{"site_name": "A", "site_url": "https://a.com", "outreach_status": "Already Exist", "preview_url": "https://a.com/p"}]},
    })
    assert res.status_code == 200
    data = res.json()
    assert data["new_listings_acquired"] == 1
    assert data["nap_score_delta"] == 20
