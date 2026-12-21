import os
import socket
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(_tmp, "scrape_test.db").replace("\\", "/")

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import scraper  # noqa: E402
from app.main import app  # noqa: E402
from app.scraper import ScrapeError, extract_profile, validate_public_url  # noqa: E402

API = "/api/v1"

SAMPLE_HTML = """
<html><head>
<title>Acme Steel | Home</title>
<meta name="description" content="Steel fasteners manufacturer">
<script type="application/ld+json">
{"@context":"https://schema.org","@graph":[
 {"@type":"Organization","name":"Acme Steel Pvt Ltd","url":"https://acme.test",
  "logo":"/logo.png","telephone":"+91 98765 43210",
  "address":{"@type":"PostalAddress","streetAddress":"Plot 5","addressLocality":"Pune",
             "addressRegion":"MH","postalCode":"411001","addressCountry":"IN"},
  "sameAs":["https://www.linkedin.com/company/acme-steel"]},
 {"@type":"Product","name":"Steel Bolt M10","sku":"BOLT-10","brand":{"name":"Acme"},
  "offers":{"@type":"Offer","price":"10.50","priceCurrency":"INR"}}]}
</script></head>
<body>
<a href="mailto:Sales@Acme.test?subject=hi">Email</a>
<a href="tel:+919876543210">Call</a>
<p>GSTIN: 27AAPFU0939F1ZV. Backup mobile 98765 43210. icon@2x.png</p>
<a href="https://www.facebook.com/acmesteel">fb</a>
<a href="https://www.facebook.com/sharer/sharer.php?u=x">share</a>
<a href="/contact-us">Contact</a>
</body></html>
"""


def test_extract_profile():
    d = extract_profile(SAMPLE_HTML, "https://acme.test/")
    assert d["name"] == "Acme Steel Pvt Ltd"
    assert d["description"] == "Steel fasteners manufacturer"
    assert d["logo_url"] == "https://acme.test/logo.png"
    assert d["address"] == "Plot 5, Pune, MH, 411001, IN"
    assert d["emails"] == ["sales@acme.test"]          # lowercased, image filename ignored
    assert d["phones"] == ["+919876543210"]            # same number de-duplicated
    assert d["gstins"] == ["27AAPFU0939F1ZV"]
    assert d["social_links"]["linkedin"].endswith("acme-steel")
    assert d["social_links"]["facebook"] == "https://www.facebook.com/acmesteel"  # share link skipped
    assert d["products"][0]["name"] == "Steel Bolt M10"
    assert d["products"][0]["price"] == "10.50" and d["products"][0]["currency"] == "INR"
    assert scraper._extra_page(SAMPLE_HTML, "https://acme.test/") == "https://acme.test/contact-us"


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://localhost/", "http://[::1]/", "http://169.254.169.254/latest/meta-data/",
    "http://10.0.0.5/", "http://192.168.1.1/", "http://0.0.0.0/", "http://[::ffff:127.0.0.1]/",
    "ftp://93.184.216.34/", "file:///etc/passwd", "http://user:pw@93.184.216.34/",
    "http://93.184.216.34:8080/",
])
def test_blocked_urls(url):
    with pytest.raises(ScrapeError):
        validate_public_url(url)


def test_public_ip_allowed():
    assert validate_public_url("https://93.184.216.34/") == "https://93.184.216.34/"


def _fake_dns(monkeypatch, table):
    def fake(host, port, *a, **kw):
        ip = table.get(host) or host
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]
    monkeypatch.setattr(scraper.socket, "getaddrinfo", fake)


def test_redirect_to_internal_address_is_blocked(monkeypatch):
    _fake_dns(monkeypatch, {"good.test": "93.184.216.34", "evil.test": "169.254.169.254"})

    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(302, headers={"location": "http://evil.test/secret"})

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    with pytest.raises(ScrapeError):
        scraper.fetch_page("http://good.test/", client)


def test_robots_txt_is_respected(monkeypatch):
    _fake_dns(monkeypatch, {"good.test": "93.184.216.34"})

    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, headers={"content-type": "text/plain"},
                                  text="User-agent: *\nDisallow: /")
        return httpx.Response(200, headers={"content-type": "text/html"}, text="<html></html>")

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    with pytest.raises(ScrapeError) as exc:
        scraper.fetch_page("http://good.test/", client)
    assert exc.value.status_code == 403


def test_full_scrape_with_contact_page(monkeypatch):
    _fake_dns(monkeypatch, {"acme.test": "93.184.216.34"})
    contact = "<html><body><address>Plot 5, Pune 411001</address><a href='mailto:info@acme.test'>m</a></body></html>"

    def handler(request):
        html = {"/": SAMPLE_HTML, "/contact-us": contact}.get(request.url.path)
        if request.url.path == "/robots.txt" or html is None:
            return httpx.Response(404)
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text=html)

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    d = scraper.scrape_seller("http://acme.test/", client)
    assert d["pages_scraped"] == ["http://acme.test/", "http://acme.test/contact-us"]
    assert "info@acme.test" in d["emails"] and "sales@acme.test" in d["emails"]


def _register(c, email, ctype="buyer"):
    r = c.post(f"{API}/auth/register", json={"company_name": email.split("@")[0], "company_type": ctype,
               "email": email, "password": "Password123", "full_name": "Tester"})
    assert r.status_code == 201, r.text
    t = c.post(f"{API}/auth/login", data={"username": email, "password": "Password123"})
    return {"Authorization": f"Bearer {t.json()['access_token']}"}


def test_scrape_endpoint(monkeypatch):
    from app.config import settings
    import app.routers.scrape as scrape_router

    with TestClient(app) as c:
        h = _register(c, "buyer1@x.com")
        other = _register(c, "buyer2@x.com")

        # unauthenticated users are rejected; bad input is rejected
        assert c.post(f"{API}/seller-scrape", json={"url": "https://acme.test"}).status_code == 401
        assert c.post(f"{API}/seller-scrape", headers=h, json={"url": "not a url"}).status_code == 422

        # success
        monkeypatch.setattr(scrape_router, "scrape_seller", lambda url: {"name": "Acme", "emails": ["a@acme.test"]})
        r = c.post(f"{API}/seller-scrape", headers=h, json={"url": "https://acme.test/about"})
        assert r.status_code == 201, r.text
        assert r.json()["domain"] == "acme.test" and r.json()["data"]["name"] == "Acme"
        sid = r.json()["id"]

        # blocked/failed scrape returns the error and is recorded
        def boom(url):
            raise ScrapeError("This address is not allowed", 400)
        monkeypatch.setattr(scrape_router, "scrape_seller", boom)
        r = c.post(f"{API}/seller-scrape", headers=h, json={"url": "http://169.254.169.254/"})
        assert r.status_code == 400
        rows = c.get(f"{API}/seller-scrape", headers=h).json()
        assert [x["status"] for x in rows] == ["failed", "done"]

        # results are private to the company
        assert c.get(f"{API}/seller-scrape/{sid}", headers=h).status_code == 200
        assert c.get(f"{API}/seller-scrape/{sid}", headers=other).status_code == 404
        assert c.get(f"{API}/seller-scrape", headers=other).json() == []

        # hourly rate limit
        monkeypatch.setattr(settings, "scrape_hourly_limit", 2)
        assert c.post(f"{API}/seller-scrape", headers=h, json={"url": "https://acme.test"}).status_code == 429


def test_whatsapp_numbers_and_empty_icon():
    from bs4 import BeautifulSoup
    from app.scraper import _phones
    html = ('<a href="https://web.whatsapp.com/send?phone=919922709560&text">w</a>'
            '<a href="https://wa.me/919822011223">w2</a>'
            '<a href="https://api.whatsapp.com/send/?phone=%2B919876543210&text=hi">w3</a>')
    assert _phones(BeautifulSoup(html, "html.parser"), "") == ["+919922709560", "+919822011223", "+919876543210"]
    assert extract_profile("<html><head><link rel=icon href=data:,></head></html>", "https://a.test/")["logo_url"] == ""


def test_contacts_from_structured_data_cloudflare_and_obfuscated_text():
    import json
    ld = {"@type": "Organization", "name": "Moseta Test", "address": {"addressCountry": "IN"},
          "telephone": "+91 98765 43210",
          "contactPoint": [{"@type": "ContactPoint", "email": "hello@mosetatest.example", "telephone": "+91 20 4000 1234"}]}
    # 'info@mosetatest.example' hidden the way Cloudflare does it (hex, XOR with first byte)
    key = 0x42
    hexmail = f"{key:02x}" + "".join(f"{ord(c) ^ key:02x}" for c in "info@mosetatest.example")
    html = (
        "<html><head><title>Moseta Test</title>"
        f'<script type="application/ld+json">{json.dumps(ld)}</script></head><body>'
        f'<a class="__cf_email__" data-cfemail="{hexmail}">[email protected]</a>'
        "<p>Sales: sales [at] mosetatest [dot] example</p>"
        "<p>Overseas: +44 20 7946 0958</p></body></html>"
    )
    data = scraper.extract_profile(html, "https://mosetatest.example/")
    assert "hello@mosetatest.example" in data["emails"]      # from contactPoint
    assert "info@mosetatest.example" in data["emails"]       # Cloudflare-hidden
    assert "sales@mosetatest.example" in data["emails"]      # written as [at] / [dot]
    assert "+919876543210" in data["phones"]                 # telephone in structured data
    # the site marks its own numbers, so a number that only appears in the page text is not trusted
    assert not any(p.startswith("+44") for p in data["phones"])
    assert len(data["phones"]) == len(set(data["phones"]))


def test_contact_page_fallback_paths():
    html = "<html><body><a href='/products'>Products</a></body></html>"
    pages = scraper._extra_pages(html, "https://shop.example/")
    assert pages == ["https://shop.example/contact", "https://shop.example/contact-us"]
