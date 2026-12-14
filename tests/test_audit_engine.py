"""Unit & integration tests for Ground Truth extraction, directory discovery, timeouts, and TTL cache."""

import asyncio
import httpx
import pytest

from api.audit_engine import (
    _score_candidate,
    audit_listing,
    extract_ground_truth,
    normalize_domain,
    normalize_phone,
    strip_legal_suffixes,
)


def test_normalization_and_legal_suffixes():
    assert normalize_domain("https://www.Example-Hotel.com/overview/?utm_source=x") == "example-hotel.com"
    assert normalize_phone("+1 (714) 719-9510") == "7147199510"
    assert strip_legal_suffixes("Acme Hospitality, LLC") == "Acme Hospitality"


def test_candidate_scoring_rejects_generic_urls():
    gt = {"business_name": "West Coast BBQ, LLC", "domain": "wcbbq.com", "phone": "714-719-9510", "city": "La Habra"}
    assert _score_candidate("https://www.yellowpages.com/search?search_terms=bbq", "BBQ", "", "yellowpages.com", gt) < 0
    assert _score_candidate("https://www.yellowpages.com/la-habra-ca/mip/west-coast-bbq-123", "West Coast BBQ", "wcbbq.com", "yellowpages.com", gt) >= 60


def test_extract_ground_truth_jsonld_and_contact(monkeypatch):
    home_html = """
    <html><head>
      <script type="application/ld+json">
      {"@context":"https://schema.org","@graph":[{"@type":"Hotel","name":"Grand Oasis Hotel","sameAs":["https://www.yellowpages.com/mip/grand-oasis"]}]}
      </script>
    </head><body><footer><a href="https://www.manta.com/c/grand-oasis">Manta</a></footer></body></html>
    """
    contact_html = '<html><body><address>123 Ocean Blvd, Miami, FL 33139</address><a href="tel:+13055551234">Call</a></body></html>'

    async def mock_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/contact":
            return httpx.Response(200, text=contact_html)
        if request.url.path in ("/contact-us", "/about"):
            return httpx.Response(404)
        return httpx.Response(200, text=home_html)

    transport = httpx.MockTransport(mock_handler)
    orig_client = httpx.AsyncClient

    def patched_client(*args, **kwargs):
        kwargs["transport"] = transport
        return orig_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", patched_client)
    gt = asyncio.run(extract_ground_truth("https://grandoasis.com/", known_domains={"yellowpages.com", "manta.com"}))
    assert gt["business_name"] == "Grand Oasis Hotel"
    assert gt["phone"] == "+13055551234"
    assert "123 Ocean Blvd" in gt["address"]
    assert gt["outbound_matches"]["yellowpages.com"] == "https://www.yellowpages.com/mip/grand-oasis"
    assert gt["outbound_matches"]["manta.com"] == "https://www.manta.com/c/grand-oasis"


def test_timeout_isolation_and_ttl_cache():
    calls = {"count": 0}

    async def mock_handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if "slowdir.com" in str(request.url):
            raise httpx.ReadTimeout("Simulated timeout")
        return httpx.Response(200, text="<html><body>Grand Oasis Hotel grandoasis.com 3055551234</body></html>")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
            gt = {
                "business_name": "Grand Oasis Hotel",
                "domain": "grandoasis.com",
                "phone": "305-555-1234",
                "outbound_matches": {
                    "gooddir.com": "https://gooddir.com/grand-oasis",
                    "slowdir.com": "https://slowdir.com/grand-oasis",
                },
            }
            d_good = {"name": "GoodDir", "url": "https://gooddir.com/", "type": "Directory"}
            d_slow = {"name": "SlowDir", "url": "https://slowdir.com/", "type": "Directory"}

            row1, hit1 = await audit_listing(client, d_good, gt, force_refresh=True)
            assert row1["outreach_status"] == "Already Exist"
            assert hit1 is False

            # Second call should hit TTL cache
            row2, hit2 = await audit_listing(client, d_good, gt, force_refresh=False)
            assert hit2 is True
            assert row2["preview_url"] == "https://gooddir.com/grand-oasis"

            # Slow/timeout directory should not crash
            row_slow, _ = await audit_listing(client, d_slow, gt, force_refresh=True)
            assert row_slow["outreach_status"] == "Exist with Error"

    asyncio.run(run())
