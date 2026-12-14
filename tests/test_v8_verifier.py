"""Tests for v8.0: Multi-Tier Verification Pipeline (Direct -> JS/WAF Fallback -> Snippet)."""

import asyncio
import httpx

from api.verifier import verify_listing_url


def test_tier1_403_triggers_tier2_fallback_phone_mismatch():
    async def mock_handler(request: httpx.Request) -> httpx.Response:
        if "r.jina.ai" in str(request.url):
            return httpx.Response(200, text="Grand Oasis Hotel\nWebsite: https://grandoasis.com\nPhone: (305) 999-0000\nWelcome to our listing page.")
        return httpx.Response(403, text="Attention Required! | Cloudflare")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
            gt = {"business_name": "Grand Oasis Hotel", "domain": "grandoasis.com", "phone": "305-555-1234"}
            res = await verify_listing_url("https://dir.com/grand-oasis", gt, client)
            assert res["verification_method"] == "js_waf_fallback"
            assert res["outreach_status"] == "Exist with Error"
            assert "Wrong or missing phone" in res["outreach_notes"]

    asyncio.run(run())


def test_soft_404_classified_as_opportunity():
    async def mock_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html><body>This business listing has been removed.</body></html>")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
            gt = {"business_name": "Grand Oasis Hotel", "domain": "grandoasis.com", "phone": "305-555-1234"}
            res = await verify_listing_url("https://dir.com/removed", gt, client)
            assert res["outreach_status"] == "Opportunity"

    asyncio.run(run())


def test_tier3_snippet_fallback_when_tier2_times_out():
    async def mock_handler(request: httpx.Request) -> httpx.Response:
        if "r.jina.ai" in str(request.url):
            raise httpx.ReadTimeout("Tier 2 timeout")
        return httpx.Response(403, text="Forbidden")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
            gt = {"business_name": "Grand Oasis Hotel", "domain": "grandoasis.com", "phone": "305-555-1234"}
            res = await verify_listing_url("https://dir.com/blocked", gt, client)
            assert res["verification_method"] == "snippet_fallback"
            assert res["outreach_status"] == "Already Exist"

    asyncio.run(run())
