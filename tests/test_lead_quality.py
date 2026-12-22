from app.discovery import BLOCKED_DOMAINS, is_blocked, is_dealer_page, tidy_phones


def test_toll_free_dropped_and_mobile_first():
    phones = ["+912240001234", "18001234567", "+919822011223"]
    assert tidy_phones(phones) == ["+919822011223", "+912240001234"]


def test_only_toll_free_leaves_nothing():
    assert tidy_phones(["18001234567", "1860123456"]) == []


def test_brand_site_without_dealer_word_is_rejected():
    brand = {"name": "CoolBrand", "description": "We manufacture air conditioners since 1990"}
    assert not is_dealer_page(brand, "CoolBrand official site", "air conditioner")


def test_dealer_page_for_the_product_is_accepted():
    shop = {"name": "Sharma Traders", "description": "Authorized dealer of air conditioners in Pune"}
    assert is_dealer_page(shop, "", "air conditioner")


def test_dealer_of_another_product_is_rejected():
    shop = {"name": "Sharma Traders", "description": "Authorized dealer of mobile phones"}
    assert not is_dealer_page(shop, "", "air conditioner")


def test_directory_sites_are_blocked():
    assert "go4worldbusiness.com" in BLOCKED_DOMAINS
    assert is_blocked("www.go4worldbusiness.com".removeprefix("www."))


from app.discovery import mentions_category, tidy_phones as _tp  # noqa: E402


def test_short_category_does_not_match_account_or_access():
    assert not mentions_category("access to stock market data, account manager", "ac")
    assert mentions_category("split ac dealer in pune", "ac")
    assert mentions_category("authorised air conditioner dealer", "ac")


def test_only_indian_numbers_and_at_most_four():
    phones = ["923136500739", "+442079460958", "+919822011223", "+919822011224", "+919822011225",
              "+919822011226", "+919822011227"]
    assert _tp(phones) == ["+919822011223", "+919822011224", "+919822011225", "+919822011226"]


def test_foreign_and_directory_sites_blocked():
    assert is_blocked("saengineering.com.pk")
    assert is_blocked("bulkvyapar.in")
    assert not is_blocked("jasacplaza.com")


from app.discovery import looks_foreign_or_unrelated  # noqa: E402


def test_foreign_and_research_pages_are_rejected():
    assert looks_foreign_or_unrelated({"name": "Genie Air", "address": "15041 Calvert Street, Los Angeles, CA, 91411, US"}, "")
    assert looks_foreign_or_unrelated({"name": "Alien Air Conditioning", "description": "Serving Phoenix, Arizona"}, "")
    assert looks_foreign_or_unrelated({"name": "Techsci Research", "description": "Market research reports"}, "")


def test_indian_dealer_is_kept():
    shop = {"name": "JAS AC Plaza", "description": "Authorized AC dealer in Mohali", "address": "Sco 74, Kharar, Mohali, 140301, IN"}
    assert not looks_foreign_or_unrelated(shop, "")
    assert is_dealer_page(shop, "", "ac")


def test_generic_supplier_without_dealer_word_is_rejected():
    assert not is_dealer_page({"name": "World Mart Export", "description": "Leading supplier and exporter of ac"}, "", "ac")


from app.discovery import has_india_signal  # noqa: E402


def test_us_style_number_without_india_proof_is_rejected():
    galaxy = {"name": "Galaxy Heating & Air Conditioning", "description": "Heating and air conditioning", "address": ""}
    assert not has_india_signal(galaxy, "", "galaxyservices.com", None)


def test_india_proof_is_accepted():
    assert has_india_signal({"name": "x", "gstins": ["24AAGCV5682A1ZF"]}, "", "x.com", None)
    assert has_india_signal({"name": "x", "address": "Vesu, Surat, 395007"}, "", "x.com", None)
    assert has_india_signal({"name": "x"}, "", "shantikrupa.in", None)
    assert has_india_signal({"name": "Sabar Air", "description": "AC dealer in Ahmedabad"}, "", "sabarair.com", None)
    assert not has_india_signal({"name": "x"}, "", "x.com", "Mohali")  # the searched place alone is no proof


def test_us_zip_address_is_foreign():
    perdomo = {"name": "Perdomo", "address": "Find a Store Near You 7715 NW 62nd St, MIAMI, FL 33166 Naples Store"}
    assert looks_foreign_or_unrelated(perdomo, "")


from app.discovery import gstin_state_matches, normalize_location  # noqa: E402


def test_misspelled_place_is_fixed():
    assert normalize_location("Hariyana") == "haryana"
    assert normalize_location("Banglore") == "bangalore"


def test_gstin_state_must_fit_the_searched_state():
    assert gstin_state_matches(["06CKXPM8730L1Z9"], "haryana")
    assert not gstin_state_matches(["07ASHPG5618H1ZR"], "haryana")     # Delhi GSTIN in a Haryana search
    assert gstin_state_matches([], "haryana")                          # no GSTIN: no judgement
    assert gstin_state_matches(["07ASHPG5618H1ZR"], "some small town")  # unknown place: no judgement


def test_landline_area_must_fit_the_address():
    bangalore_line = ["+918047628569"]
    assert tidy_phones(bangalore_line, "125 Shivaji Marg, Ambala Cantt, Haryana") == []
    assert tidy_phones(bangalore_line, "MG Road, Bengaluru, Karnataka") == bangalore_line
    assert tidy_phones(["+919822011223"], "Ambala") == ["+919822011223"]   # mobiles are never judged by area
    assert tidy_phones(bangalore_line, "") == bangalore_line               # no address: cannot judge


def test_uttarakhand_spellings_and_places():
    assert normalize_location("Uttrakhand") == "uttarakhand"
    assert has_india_signal({"name": "Cool Point", "address": "Rajpur Road, Dehradun"}, "", "coolpoint.com", None)
    assert not gstin_state_matches(["06CKXPM8730L1Z9"], "Uttrakhand")      # Haryana GSTIN in an Uttarakhand search


def test_lead_generation_tool_is_not_a_dealer():
    tool = {"name": "AeroLeads", "description": "B2B contact database and lead generation tool for sales teams", "address": ""}
    assert looks_foreign_or_unrelated(tool, "")


def test_job_left_running_by_a_restart_is_marked_failed():
    from app.database import Base, SessionLocal, engine
    from app.main import fail_stale_jobs
    from app.models import DiscoveryJob

    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        job = DiscoveryJob(company_id=1, requested_by=1, source_url="https://x.test/", status="running")
        done = DiscoveryJob(company_id=1, requested_by=1, source_url="https://y.test/", status="done")
        db.add_all([job, done])
        db.commit()
        job_id, done_id = job.id, done.id
    assert fail_stale_jobs() >= 1
    with SessionLocal() as db:
        assert db.get(DiscoveryJob, job_id).status == "failed"
        assert "restarted" in db.get(DiscoveryJob, job_id).error
        assert db.get(DiscoveryJob, done_id).status == "done"


def test_slow_site_stops_fetching_extra_pages_after_its_deadline(monkeypatch):
    import time
    from app import scraper

    calls = []

    def fake_fetch(url, client):
        calls.append(url)
        return url, '<html><body><a href="/contact">Contact</a><a href="/about">About</a><a href="/terms">Terms</a></body></html>'

    monkeypatch.setattr(scraper, "fetch_page", fake_fetch)
    scraper.scrape_seller("https://slow.test/", deadline=time.monotonic() - 1)  # deadline already passed
    assert calls == ["https://slow.test/"]          # only the first page; no contact / about / terms pages
    calls.clear()
    scraper.scrape_seller("https://slow.test/", deadline=time.monotonic() + 60, gst_page=False)
    assert "https://slow.test/terms" not in calls and len(calls) >= 2


def test_robots_txt_is_downloaded_once_per_website(monkeypatch):
    from app import scraper

    fetched = []

    def fake_fetch(url, kinds, client):
        fetched.append(url)
        return 200, url, "User-agent: *\nDisallow: /private"

    monkeypatch.setattr(scraper, "_fetch", fake_fetch)

    class Client:  # a stand-in for the real HTTP client
        pass

    client = Client()
    assert scraper.allowed_by_robots("https://shop.test/contact", client)
    assert scraper.allowed_by_robots("https://shop.test/about", client)
    assert not scraper.allowed_by_robots("https://shop.test/private/x", client)
    assert fetched == ["https://shop.test/robots.txt"]            # one download for three pages


def test_home_page_is_skipped_when_the_first_page_was_enough():
    from app.discovery import _is_enough

    assert _is_enough({"phones": ["+919822011223"], "address": "Surat", "gstins": []})
    assert _is_enough({"phones": ["+919822011223"], "address": "", "gstins": ["24AYLPK9311M1Z2"]})
    assert not _is_enough({"phones": [], "address": "Surat", "gstins": []})
    assert not _is_enough({"phones": ["+919822011223"], "address": "", "gstins": []})


def test_supplier_or_trader_shop_is_accepted_but_not_a_factory():
    shop = {"name": "Shree Traders", "description": "Supplier of split AC and window AC in Surat"}
    assert is_dealer_page(shop, "", "ac")
    sales = {"name": "Cool Point", "description": "AC sales and service in Surat"}
    assert is_dealer_page(sales, "", "ac")
    factory = {"name": "Polar Industries", "description": "Manufacturer and supplier of AC units"}
    assert not is_dealer_page(factory, "", "ac")
    exporter = {"name": "World Mart Export", "description": "Leading supplier and exporter of ac"}
    assert not is_dealer_page(exporter, "", "ac")


def test_lead_output_shows_which_search_found_it():
    from app.schemas import DealerLeadOut

    assert "source_query" in DealerLeadOut.model_fields


def test_search_sends_india_hint_and_retries_without_it(monkeypatch):
    from app import search

    monkeypatch.setattr(search.settings, "tavily_api_key", "k", raising=False)
    sent = []

    class Resp:
        def __init__(self, code):
            self.status_code = code

        def json(self):
            return {"results": [{"title": "t", "url": "https://a.in", "content": "c"}]}

    def fake_post(url, json, **_):
        sent.append(dict(json))
        return Resp(400 if "country" in json else 200)

    monkeypatch.setattr(search.httpx, "post", fake_post)
    out = search.search_web("ac dealers in surat", 5)
    assert out and out[0]["url"] == "https://a.in"
    assert sent[0].get("country") == "india"
    assert "country" not in sent[1]


def test_brand_sites_and_dealer_recruiting_pages_are_not_leads():
    from app import discovery as d

    assert d.is_blocked("www.daikinindia.com".removeprefix("www."))
    assert d.is_blocked("voltas.com")
    recruiting = {"name": "Cool Brand AC", "description": "Leading air conditioner maker. Become a dealer today: dealership enquiry open."}
    assert d.is_dealer_page(recruiting, "", "air conditioner") is False
    real = {"name": "Sharma Cooling", "description": "Authorized air conditioner dealer and distributor in Surat."}
    assert d.is_dealer_page(real, "", "air conditioner") is True


def test_several_keywords():
    from app import discovery as d

    assert d.split_keywords("Air Conditioner, cooler / split ac or Cooler") == ["air conditioner", "cooler", "split ac"]
    qs = d.build_queries("air conditioner, cooler", "Surat")
    assert qs[0] == "air conditioner dealers in Surat" and qs[1] == "cooler dealers in Surat"
    assert d.mentions_category("we sell air cooler and desert coolers", "air conditioner, cooler")
    assert d.mentions_category("authorised air conditioning dealer", "air conditioner, cooler")
    assert not d.mentions_category("best air purifier shop", "air conditioner, cooler")  # 'air' alone is not enough
    assert d.mentions_category("daikin ac showroom", "ac")


def test_shops_without_the_word_dealer_now_count():
    from app import discovery as d

    shop = {"name": "Sharma Cooling Solutions", "description": "AC sales, installation and repair in Pune."}
    assert d.is_dealer_page(shop, "", "air conditioner, ac")
    maker = {"name": "Polar Industries", "description": "AC manufacturer and exporter, sales worldwide."}
    assert not d.is_dealer_page(maker, "", "ac")
    assert d.SCAN_FACTOR >= 6
