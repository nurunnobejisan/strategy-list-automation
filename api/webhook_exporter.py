"""SSRF-safe Webhook & Google Apps Script Sheets Dispatcher for v9.0."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlparse
import httpx
from fastapi import HTTPException


def validate_public_url(url: str) -> str:
    """Reject loopback, link-local, and private IPv4/IPv6 SSRF targets."""
    p = urlparse(url.strip())
    if p.scheme not in ("http", "https") or not p.hostname:
        raise HTTPException(status_code=400, detail="Invalid URL scheme or host")
    host = p.hostname.lower()
    if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        raise HTTPException(status_code=400, detail="Loopback/localhost URLs are blocked")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise HTTPException(status_code=400, detail="Private/reserved IP addresses are blocked")
    except ValueError:
        pass
    return url.strip()


def filter_export_rows(rows: list[dict], export_filter: str = "all") -> list[dict]:
    if export_filter == "errors_only":
        return [r for r in rows if r.get("outreach_status") == "Exist with Error"]
    if export_filter == "opportunities_only":
        return [r for r in rows if r.get("outreach_status") in ("AM Approved", "Paid listing", "Opportunity")]
    if export_filter == "competitor_gaps":
        return [r for r in rows if r.get("competitor_gap")]
    return rows


async def dispatch_webhook(
    webhook_url: str,
    payload: dict,
    secret_header: str | None = None,
) -> dict:
    safe_url = validate_public_url(webhook_url)
    headers = {"Content-Type": "application/json"}
    if secret_header:
        headers["X-Webhook-Secret"] = secret_header
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
        r = await client.post(safe_url, json=payload, headers=headers)
        return {
            "status_code": r.status_code,
            "delivered_rows": len(payload.get("rows", [])),
            "response_preview": r.text[:200],
        }
