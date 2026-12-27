import asyncio
import httpx
from fastapi.testclient import TestClient

from api.security import validate_public_url
from api.crawler import normalize_crawl_url, classify_page, parse_robots_txt, crawl_website
from api.index import app


def test_ssrf_blocks_private_and_localhost():
    assert validate_public_url("http://localhost:8000")[0] is False
    assert validate_public_url("http://127.0.0.1/admin")[0] is False
    assert validate_public_url("http://169.254.169.254/latest/meta-data")[0] is False
    assert validate_public_url("http://10.0.0.1/")[0] is False
    assert validate_public_url("file:///etc/passwd")[0] is False
    assert validate_public_url("https://example.com")[0] is True


def test_normalize_crawl_url_strips_tracking_and_fragments():
    u = "https://Example.com/about/?utm_source=google&fbclid=123&page=2#team"
    assert normalize_crawl_url(u) == "https://example.com/about?page=2"


def test_classify_page():
    assert classify_page("https://example.com/") == "Homepage"
    assert classify_page("https://example.com/about-us") == "About"
    assert classify_page("https://example.com/contact") == "Contact"
    assert classify_page("https://example.com/locations/dhaka") == "Location"
    assert classify_page("https://example.com/blog/seo-guide") == "Article"


def test_parse_robots_txt():
    txt = """
    User-agent: *
    Disallow: /admin/
    Disallow: /private/
    Sitemap: https://example.com/sitemap.xml
    """
    disallowed, sitemaps = parse_robots_txt(txt)
    assert disallowed == ["/admin/", "/private/"]
    assert sitemaps == ["https://example.com/sitemap.xml"]


def test_crawl_website_mocked():
    pages = {
        "https://example.com/robots.txt": (200, "User-agent: *\nDisallow: /admin/\n"),
        "https://example.com/sitemap.xml": (404, ""),
        "https://example.com/": (200, "<html><title>Home</title><a href='/about'>About</a><a href='/admin/secret'>Admin</a></html>"),
        "https://example.com/about": (200, "<html><title>About Us</title></html>"),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        code, body = pages.get(str(request.url), (404, "Not Found"))
        return httpx.Response(code, text=body, request=request)

    async def _run():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await crawl_website("https://example.com/", max_depth=1, max_urls=10, client=client)

    res = asyncio.run(_run())
    urls = {p["url"] for p in res["pages"]}
    assert "https://example.com/" in urls
    assert "https://example.com/about" in urls
    assert res["stats"]["blocked_by_robots"] >= 1


def test_api_crawl_blocks_ssrf():
    client = TestClient(app)
    r = client.post("/api/crawl", json={"website_url": "http://127.0.0.1:8080"})
    assert r.status_code == 200
    assert "error" in r.json()
