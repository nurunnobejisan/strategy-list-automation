from fastapi.testclient import TestClient
from api.index import app
from api.seo_audit import evaluate_local_seo_and_geo


def test_evaluate_local_seo_and_geo():
    res = evaluate_local_seo_and_geo(
        ground_truth={"business_name": "Acme Co", "phone": "", "address": "123 Main St"},
        crawl_result={"pages": [{"url": "https://acme.com/about", "classification": "About"}]},
        rows=[{"outreach_status": "Exist with Error"}, {"outreach_status": "AM Approved"}],
    )
    assert 0 <= res["readiness_score"] <= 100
    assert res["checks"]["has_about_page"] is True
    assert res["checks"]["has_phone"] is False
    assert len(res["recommendations"]) >= 2


def test_api_seo_audit():
    client = TestClient(app)
    r = client.post("/api/seo-audit", json={"ground_truth": {"business_name": "Acme"}})
    assert r.status_code == 200
    assert "readiness_score" in r.json()
