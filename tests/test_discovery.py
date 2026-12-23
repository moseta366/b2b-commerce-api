from fastapi.testclient import TestClient  # noqa: E402

from app import discovery  # noqa: E402
from app.config import settings  # noqa: E402
from app.main import app  # noqa: E402
from app.scraper import ScrapeError  # noqa: E402

API = "/api/v1"

BRAND = {"name": "Moseta Cooling", "description": "Manufacturer of air conditioners",
         "website": "https://moseta.test", "emails": [], "phones": [], "gstins": [],
         "address": "", "social_links": {}, "products": [], "pages_scraped": ["https://moseta.test/"]}


def dealer(name, emails=(), phones=(), desc="Authorized air conditioner dealer"):
    return {"name": name, "description": desc, "website": f"https://{name.lower().replace(' ', '')}.test",
            "emails": list(emails), "phones": list(phones), "gstins": [], "address": "Pune",
            "social_links": {}, "products": [], "pages_scraped": []}


SEARCH_RESULTS = [
    {"title": "Cool Air Dealers", "url": "https://coolair.test/ac", "snippet": "air conditioner dealer in Pune"},
    {"title": "Cool Air again", "url": "https://www.coolair.test/other", "snippet": "duplicate domain"},
    {"title": "Listing", "url": "https://www.indiamart.com/x", "snippet": "marketplace, must be skipped"},
    {"title": "Moseta itself", "url": "https://moseta.test/dealers", "snippet": "own site, must be skipped"},
    {"title": "No Contact Co", "url": "https://nocontact.test/", "snippet": "air conditioner dealer"},
    {"title": "Unrelated", "url": "https://flowers.test/", "snippet": "fresh flowers shop"},
    {"title": "Blocked Site", "url": "https://robots-no.test/", "snippet": "air conditioner dealer"},
    {"title": "Formula Co", "url": "https://formula.test/", "snippet": "air conditioner distributor"},
]


def fake_scrape(url, **_):
    if "moseta.test" in url:
        return dict(BRAND)
    if "coolair.test" in url:
        return dealer("Cool Air", emails=["sales@coolair.test"], phones=["+919876543210"])
    if "nocontact.test" in url:
        return dealer("No Contact Co")
    if "flowers.test" in url:
        return dealer("Flower Shop", emails=["hi@flowers.test"], desc="Fresh flowers and bouquets")
    if "formula.test" in url:
        return dealer("=HYPERLINK(evil)", emails=["info@formula.test"], phones=["+919822011223"], desc="air conditioner distributor")
    raise ScrapeError("This website's robots.txt does not allow automated access", 403)


def register(c, email):
    r = c.post(f"{API}/auth/register", json={"company_name": email.split("@")[0], "company_type": "seller",
               "email": email, "password": "Password123", "full_name": "Tester"})
    assert r.status_code == 201, r.text
    t = c.post(f"{API}/auth/login", data={"username": email, "password": "Password123"})
    return {"Authorization": f"Bearer {t.json()['access_token']}"}


def test_infer_category_and_queries():
    assert discovery.infer_category(BRAND) == "air conditioners"
    prof = dict(BRAND, products=[{"name": "Split AC 1.5 Ton"}, {"name": "Window AC 1 Ton"}])
    assert "ac" in discovery.infer_category(prof).split()
    assert discovery.build_queries("air conditioner", "Pune")[0] == "air conditioner dealers in Pune"
    assert discovery.build_queries("air conditioner", None)[0].endswith("in India")


def test_blocked_domains():
    assert discovery.is_blocked("www.indiamart.com".removeprefix("www."))
    assert discovery.is_blocked("m.indiamart.com")
    assert not discovery.is_blocked("coolair.test")


def test_discovery_flow(monkeypatch):
    monkeypatch.setattr(discovery, "scrape_seller", fake_scrape)
    monkeypatch.setattr(discovery, "search_web", lambda q, n, ex: SEARCH_RESULTS)

    with TestClient(app) as c:
        h = register(c, "maker@x.com")
        other = register(c, "other@x.com")
        body = {"url": "https://moseta.test", "location": "Pune"}

        # not configured -> clear error; needs login
        monkeypatch.setattr(settings, "tavily_api_key", None)
        assert c.post(f"{API}/dealer-discovery", headers=h, json=body).status_code == 503
        monkeypatch.setattr(settings, "tavily_api_key", "tvly-test")
        assert c.post(f"{API}/dealer-discovery", json=body).status_code == 401

        r = c.post(f"{API}/dealer-discovery", headers=h, json=body)
        assert r.status_code == 202, r.text
        job_id = r.json()["id"]

        job = c.get(f"{API}/dealer-discovery/{job_id}", headers=h).json()
        assert job["status"] == "done", job
        assert job["category"] == "air conditioners"

        leads = c.get(f"{API}/dealer-leads", headers=h, params={"job_id": job_id}).json()
        domains = sorted(x["domain"] for x in leads)
        # kept: coolair (deduped) + formula; dropped: marketplace, own site, no contact, unrelated, robots-blocked
        assert domains == ["coolair.test", "formula.test"], domains
        cool = next(x for x in leads if x["domain"] == "coolair.test")
        assert cool["emails"] == ["sales@coolair.test"] and cool["phones"] == ["+919876543210"]
        assert cool["score"] >= 5 and cool["status"] == "new"

        # running again does not duplicate known dealers
        r2 = c.post(f"{API}/dealer-discovery", headers=h, json=body)
        assert c.get(f"{API}/dealer-discovery/{r2.json()['id']}", headers=h).json()["found"] == 0
        assert len(c.get(f"{API}/dealer-leads", headers=h).json()) == 2
        # ...but the earlier dealers with no call result are listed again in the new search
        again = c.get(f"{API}/dealer-leads", headers=h, params={"job_id": r2.json()["id"]}).json()
        assert sorted(x["domain"] for x in again) == ["coolair.test", "formula.test"]
        assert all(x["job_id"] == job_id for x in again)  # they belong to the first search

        # update status, filter, export (formula-looking cells are neutralised)
        assert c.patch(f"{API}/dealer-leads/{cool['id']}", headers=h, json={"status": "contacted"}).json()["status"] == "contacted"
        assert c.patch(f"{API}/dealer-leads/{cool['id']}", headers=h, json={"status": "bogus"}).status_code == 422
        for ok in ("called", "interested", "not_interested", "not_reachable", "wrong_number"):
            assert c.patch(f"{API}/dealer-leads/{cool['id']}", headers=h, json={"status": ok}).json()["status"] == ok
        c.patch(f"{API}/dealer-leads/{cool['id']}", headers=h, json={"status": "contacted"})
        # once a call result is filled, that dealer is no longer repeated in a later search
        later = c.get(f"{API}/dealer-leads", headers=h, params={"job_id": r2.json()["id"]}).json()
        assert [x["domain"] for x in later] == ["formula.test"]
        everything = c.get(f"{API}/dealer-leads", headers=h, params={"job_id": r2.json()["id"], "scope": "all"}).json()
        assert sorted(x["domain"] for x in everything) == ["coolair.test", "formula.test"]  # all saved dealers, any status
        only_this = c.get(f"{API}/dealer-leads", headers=h, params={"job_id": r2.json()["id"], "scope": "search"}).json()
        assert only_this == []  # the second search saved nothing new itself
        assert len(c.get(f"{API}/dealer-leads", headers=h, params={"status": "contacted"}).json()) == 1
        csv_text = c.get(f"{API}/dealer-leads/export.csv", headers=h).text
        assert "sales@coolair.test" in csv_text and "'=HYPERLINK" in csv_text and ",=HYPERLINK" not in csv_text

        # private to the company
        assert c.get(f"{API}/dealer-discovery/{job_id}", headers=other).status_code == 404
        assert c.get(f"{API}/dealer-leads", headers=other).json() == []
        assert c.patch(f"{API}/dealer-leads/{cool['id']}", headers=other, json={"status": "ignored"}).status_code == 404

        # daily limit
        monkeypatch.setattr(settings, "discovery_daily_limit", 2)
        assert c.post(f"{API}/dealer-discovery", headers=h, json=body).status_code == 429


def test_job_fails_cleanly(monkeypatch):
    monkeypatch.setattr(settings, "tavily_api_key", "tvly-test")
    monkeypatch.setattr(discovery, "scrape_seller", lambda url, **_: (_ for _ in ()).throw(ScrapeError("Could not reach the website", 502)))
    with TestClient(app) as c:
        h = register(c, "fail@x.com")
        r = c.post(f"{API}/dealer-discovery", headers=h, json={"url": "https://down.test"})
        job = c.get(f"{API}/dealer-discovery/{r.json()['id']}", headers=h).json()
        assert job["status"] == "failed" and job["error"] == "Could not reach the website"


def test_keeps_scanning_until_enough_dealers_are_saved(monkeypatch):
    """Asking for 3 dealers must look past the first 3 sites, because many publish no contact."""
    results = [{"title": f"Site {i}", "url": f"https://site{i}.test/", "snippet": "air conditioner dealer"}
               for i in range(12)]

    def scrape(url, **_):
        if "moseta.test" in url:
            return dict(BRAND)
        i = int(url.split("site")[1].split(".")[0])
        # only every third site publishes an email
        return dealer(f"Site {i}", emails=[f"a@site{i}.test"], phones=[f"+91982201{i:04d}"]) if i % 3 == 2 else dealer(f"Site {i}")

    monkeypatch.setattr(discovery, "scrape_seller", scrape)
    monkeypatch.setattr(discovery, "search_web", lambda q, n, ex: results)
    monkeypatch.setattr(settings, "tavily_api_key", "tvly-test")

    with TestClient(app) as c:
        h = register(c, "scan@x.com")
        r = c.post(f"{API}/dealer-discovery", headers=h,
                   json={"url": "https://moseta.test", "category": "air conditioner", "max_dealers": 3})
        job = c.get(f"{API}/dealer-discovery/{r.json()['id']}", headers=h).json()
        assert job["status"] == "done" and job["found"] == 3, job
        assert len(c.get(f"{API}/dealer-leads", headers=h).json()) == 3


def test_more_dealers_wanted_means_more_search_queries():
    assert discovery.queries_needed(5) == 2
    assert discovery.queries_needed(10) == 3
    assert discovery.queries_needed(20) == 5
    assert len(discovery.build_queries("ac", "Pune")) >= 5


def test_stuck_search_is_closed(monkeypatch):
    from datetime import timedelta
    from app.database import SessionLocal
    from app.models import DiscoveryJob, utcnow

    monkeypatch.setattr(discovery, "scrape_seller", fake_scrape)
    monkeypatch.setattr(discovery, "search_web", lambda q, n, ex: SEARCH_RESULTS)
    monkeypatch.setattr(settings, "tavily_api_key", "tvly-test")
    with TestClient(app) as c:
        h = register(c, "stuck@x.com")
        job_id = c.post(f"{API}/dealer-discovery", headers=h, json={"url": "https://moseta.test", "location": "Pune"}).json()["id"]
        with SessionLocal() as db:
            job = db.get(DiscoveryJob, job_id)
            job.status = "running"
            job.created_at = utcnow() - timedelta(minutes=30)
            db.commit()
        out = c.get(f"{API}/dealer-discovery/{job_id}", headers=h).json()
        assert out["status"] == "failed" and "too long" in out["error"]


def test_search_is_closed_by_the_hard_limit(monkeypatch):
    import time

    monkeypatch.setattr(discovery, "OVERALL_SECONDS", 0.5)
    monkeypatch.setattr(discovery, "_pipeline", lambda db, job, stop=None: time.sleep(2))
    monkeypatch.setattr(settings, "tavily_api_key", "tvly-test")
    with TestClient(app) as c:
        h = register(c, "limit@x.com")
        r = c.post(f"{API}/dealer-discovery", headers=h, json={"url": "https://moseta.test", "location": "Pune"})
        job = c.get(f"{API}/dealer-discovery/{r.json()['id']}", headers=h).json()
        assert job["status"] == "failed" and "stopped after about 3 minutes" in job["error"]
