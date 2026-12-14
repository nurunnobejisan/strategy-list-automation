"""Tests for v9.0: SSRF-safe Webhook & Google Sheets Export Endpoints."""

import httpx
from fastapi.testclient import TestClient

from api.index import app


def test_webhook_blocks_ssrf_localhost_and_private_ips():
    tc = TestClient(app)
    for bad_url in ("http://127.0.0.1:8000/hook", "http://localhost/hook", "http://169.254.169.254/latest", "http://192.168.1.1/hook"):
        res = tc.post("/api/export/webhook", json={"webhook_url": bad_url, "rows": []})
        assert res.status_code == 400


def test_webhook_dispatches_filtered_rows(monkeypatch):
    async def mock_post(self, url, json=None, headers=None):
        return httpx.Response(200, text="ok")

    monkeypatch.setattr(httpx.AsyncClient, "post", mock_post)
    tc = TestClient(app)
    rows = [
        {"site_name": "A", "outreach_status": "Already Exist"},
        {"site_name": "B", "outreach_status": "Exist with Error"},
    ]
    res = tc.post("/api/export/webhook", json={
        "webhook_url": "https://hooks.example.com/123",
        "export_filter": "errors_only",
        "rows": rows,
    })
    assert res.status_code == 200
    assert res.json()["delivered_rows"] == 1


def test_google_sheets_sync_endpoint(monkeypatch):
    async def mock_post(self, url, json=None, headers=None):
        return httpx.Response(200, text="synced")

    monkeypatch.setattr(httpx.AsyncClient, "post", mock_post)
    tc = TestClient(app)
    res = tc.post("/api/export/google-sheets", json={
        "apps_script_url": "https://script.google.com/macros/s/abc/exec",
        "sheet_name": "Demo Strategy List",
        "export_filter": "competitor_gaps",
        "rows": [
            {"site_name": "A", "competitor_gap": True},
            {"site_name": "B", "competitor_gap": False},
        ],
    })
    assert res.status_code == 200
    assert res.json()["synced_rows"] == 1
