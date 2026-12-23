"""Dealer discovery: company URL -> product category -> search -> scrape dealer sites -> store leads.

No automatic emailing or calling happens here; it only finds and stores PUBLIC business
contact details, using the safe scraper (SSRF guard, robots.txt respected).
"""
import logging
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from urllib.parse import urlparse

from sqlalchemy import func, select

try:
    import phonenumbers
    from phonenumbers import PhoneNumberType, geocoder
except ImportError:  # optional; the checks below are skipped without it
    phonenumbers = None

from .database import SessionLocal
from .models import DealerLead, DiscoveryJob, utcnow
from .scraper import ScrapeError, new_client, scrape_seller
from .search import SearchError, search_web

log = logging.getLogger("discovery")
OVERALL_SECONDS = 170       # hard limit: a search is closed after this, keeping what it has saved
SEARCH_WAIT_SECONDS = 40    # waiting for the web search
MIN_SCORE = 3
SCAN_FACTOR = 6          # look at up to 6x the requested number of sites
BATCH_SIZE = 8           # sites scraped per round
TIME_BUDGET_SECONDS = 90   # stop waiting for more websites after this long
SITE_BUDGET_SECONDS = 20   # one website gets at most this long for its extra pages

# Marketplaces, directories, social and news sites: they block bots or are not dealers' own sites.
BLOCKED_DOMAINS = [
    "indiamart.com", "tradeindia.com", "justdial.com", "alibaba.com", "aliexpress.com", "amazon.in",
    "amazon.com", "flipkart.com", "sulekha.com", "olx.in", "exportersindia.com", "made-in-china.com",
    "facebook.com", "instagram.com", "linkedin.com", "youtube.com", "twitter.com", "x.com",
    "pinterest.com", "reddit.com", "quora.com", "wikipedia.org", "medium.com", "google.com",
    "yelp.com", "mapquest.com", "glassdoor.com", "naukri.com", "indeed.com", "zaubacorp.com",
    "go4worldbusiness.com", "tradekey.com", "ec21.com", "ecplaza.net", "yellowpages.in", "asklaila.com",
    "mouthshut.com", "dial4trade.com", "lookingfor.in", "thomasnet.com", "globalsources.com",
    "bulkvyapar.in", "starleads.in", "tofler.in", "kompass.com", "tuugo.in", "indiabizclub.com",
    "yellowpages.com", "business-standard.com", "economictimes.indiatimes.com", "trustpilot.com",
    "99acres.com", "magicbricks.com", "urbancompany.com", "quikr.com", "clickindia.com",
    "wikimapia.org", "scribd.com", "slideshare.net", "pdfcoffee.com", "alibaba.com",
    # AC brands and big chains: they are competitors or manufacturers, not dealers to sell to
    "daikinindia.com", "daikin.com", "voltas.com", "bluestarindia.com", "bluestarcooling.com",
    "lloydappliances.com", "lloyd.co.in", "hitachiaircon.com", "hitachi-hli.com", "lg.com",
    "samsung.com", "carrier.com", "carrierairconditioning.in", "panasonic.com", "godrej.com",
    "godrejappliances.com", "whirlpoolindia.com", "haier.com", "ifbappliances.com",
    "mitsubishielectric.in", "ogeneral.in", "ogeneral.com", "havells.com", "croma.com",
    "reliancedigital.in", "vijaysales.com", "tatacliq.com", "bajajelectricals.com",
    "orientelectric.com", "crompton.co.in", "symphonylimited.com", "toshiba-india.com",
]
# This app looks for dealers in India: sites from other countries are skipped.
FOREIGN_SUFFIXES = (".pk", ".ng", ".bd", ".lk", ".np", ".ae", ".sa", ".ke", ".za", ".gh", ".uk", ".us", ".au", ".ph", ".id")
DEALER_WORDS = ("dealer", "distributor", "authorized", "authorised", "reseller", "wholesale",
                "showroom", "supplier", "retailer", "stockist")
STOPWORDS = set("""
the and for with from that this are our you your all any can has have was will not but more most
best top leading lead manufacturer manufacturers manufacturing supplier suppliers exporter exporters
company companies products product quality india indian private limited ltd pvt welcome home official
website online buy shop store since years year offers offer range wide high solutions solution services
service provides provide providing trusted premium customers customer about contact us new
of in to is by at on as or an be it we ton tons kg litre liter mm cm watt watts kw hp star series model
inch pro plus max
""".split())


def host_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


def is_blocked(host: str) -> bool:
    return host.endswith(FOREIGN_SUFFIXES) or any(host == d or host.endswith("." + d) for d in BLOCKED_DOMAINS)


def infer_category(profile: dict) -> str:
    """Cheap guess of the product category from product names, else name/description."""
    names = [p["name"] for p in profile.get("products", []) if p.get("name")]
    text = " ".join(names) if names else " ".join([profile.get("name", ""), profile.get("description", "")])
    brand = set(re.findall(r"[a-z]+", (profile.get("name") or "").lower()))
    words = [w for w in re.findall(r"[a-z]{2,}", text.lower()) if w not in STOPWORDS and w not in brand]
    return " ".join(w for w, _ in Counter(words).most_common(2))


def split_keywords(category: str) -> list:
    """'air conditioner, cooler' -> ['air conditioner', 'cooler'] (separate with a comma, / or the word 'or')."""
    parts = [p.strip() for p in re.split(r"[,;/|\n]+|\s+or\s+", (category or "").lower()) if p.strip()]
    out = []
    for part in parts:
        if part not in out:
            out.append(part)
    return out[:5]


def build_queries(category: str, location: str | None) -> list:
    where = f" in {location}" if location else " in India"
    templates = [
        "{c} dealers" + where,
        "{c} distributor wholesale" + where,
        "authorized {c} dealer" + where,
        "{c} showroom retailer" + where,
        "{c} supplier stockist" + where,
    ]
    keywords = split_keywords(category) or [category]
    # one query per keyword first, then the next style of query for each keyword
    return [t.format(c=k) for t in templates for k in keywords]


def queries_needed(max_dealers: int) -> int:
    """More dealers wanted -> more search variations (each costs about 1 Tavily credit)."""
    return min(5, 2 + (max(max_dealers, 1) - 1) // 5)


TOLL_FREE_PREFIXES = ("1800", "1860", "1900")
MAX_PHONES = 4          # a real dealer shows a few numbers
DIRECTORY_PHONE_COUNT = 7  # a page with this many numbers is a directory or blog, not a dealer

# Short product names need help: "ac" must not match "account" or "access".
SYNONYMS = {"ac": ("air condition", "air-condition", "hvac"), "acs": ("air condition", "hvac")}


def _word_in(text: str, w: str) -> bool:
    w = w.rstrip("s") or w
    key = w[:6] if len(w) >= 7 else w  # 'conditioner' also finds 'conditioning'
    pattern = (r"\b" + re.escape(key) + r"\b") if len(key) <= 3 else (r"\b" + re.escape(key))
    return bool(re.search(pattern, text)) or any(syn in text for syn in SYNONYMS.get(w, ()))


def mentions_category(text: str, category: str) -> bool:
    """True when the text mentions ANY keyword phrase (all words of that phrase). Short names such as 'ac'
    must be whole words, and 'ac' also finds 'air conditioner'."""
    phrases = split_keywords(category) or [category]
    seen_words = False
    for phrase in phrases:
        words = re.findall(r"[a-z]{2,}", phrase)
        if not words:
            continue
        seen_words = True
        if all(_word_in(text, w) for w in words):
            return True
    return not seen_words


LOCATION_ALIASES = {
    "hariyana": "haryana", "hariana": "haryana", "banglore": "bangalore", "bengalore": "bangalore",
    "gurgaon": "gurugram", "bombay": "mumbai", "madras": "chennai", "calcutta": "kolkata",
    "uttarpradesh": "uttar pradesh", "tamilnadu": "tamil nadu", "madhyapradesh": "madhya pradesh",
    "uttrakhand": "uttarakhand", "utrakhand": "uttarakhand", "uttaranchal": "uttarakhand", "uttarakand": "uttarakhand",
    "gujrat": "gujarat", "rajsthan": "rajasthan", "maharastra": "maharashtra", "kerela": "kerala", "orissa": "odisha",
    "panjab": "punjab", "tamilnadu": "tamil nadu",
}
# GST state code (first 2 digits of a GSTIN) for places people search by.
GST_STATE_CODE = {
    "haryana": "06", "gurugram": "06", "faridabad": "06", "ambala": "06", "panipat": "06", "hisar": "06",
    "delhi": "07", "new delhi": "07", "punjab": "03", "ludhiana": "03", "amritsar": "03", "mohali": "03",
    "chandigarh": "04", "uttarakhand": "05", "dehradun": "05", "haridwar": "05", "rishikesh": "05", "roorkee": "05",
    "haldwani": "05", "rudrapur": "05", "rajasthan": "08", "jaipur": "08",
    "uttar pradesh": "09", "noida": "09", "ghaziabad": "09", "lucknow": "09", "kanpur": "09", "agra": "09",
    "bihar": "10", "patna": "10", "west bengal": "19", "kolkata": "19", "odisha": "21", "madhya pradesh": "23",
    "indore": "23", "bhopal": "23", "gujarat": "24", "ahmedabad": "24", "surat": "24", "vadodara": "24",
    "rajkot": "24", "maharashtra": "27", "mumbai": "27", "pune": "27", "nagpur": "27", "nashik": "27",
    "karnataka": "29", "bangalore": "29", "bengaluru": "29", "kerala": "32", "kochi": "32", "tamil nadu": "33",
    "chennai": "33", "coimbatore": "33", "madurai": "33", "telangana": "36", "hyderabad": "36",
    "andhra pradesh": "37", "visakhapatnam": "37", "vijayawada": "37",
}


def normalize_location(location: str | None) -> str | None:
    if not location:
        return location
    return " ".join(LOCATION_ALIASES.get(w, w) for w in location.strip().lower().split())


def gstin_state_matches(gstins: list, location: str | None) -> bool:
    """False only when the searched place has a known state code and NONE of the GSTINs is from that state."""
    code = GST_STATE_CODE.get((normalize_location(location) or "").strip())
    return not code or not gstins or any(g[:2] == code for g in gstins)


def _region_matches(number: str, context: str) -> bool:
    """A landline's area (e.g. 080 = Bangalore) should fit the dealer's address. Mobiles carry no area."""
    if phonenumbers is None or not context.strip():
        return True
    try:
        parsed = phonenumbers.parse(number, "IN")
        if phonenumbers.number_type(parsed) == PhoneNumberType.MOBILE:
            return True
        area = geocoder.description_for_number(parsed, "en")
    except Exception:
        return True
    words = [w.strip().lower() for w in re.split(r"[,/]", area.replace("Local", "")) if w.strip()]
    if not words or area.lower() == "india":
        return True
    context = context.lower().replace("bengaluru", "bangalore")
    return any(w.replace("bengaluru", "bangalore") in context for w in words)


def tidy_phones(phones: list, context: str = "") -> list:
    """Drop toll-free / customer-care numbers and list mobile numbers first (they are the ones that get answered)."""
    kept = []
    for p in phones:
        national = re.sub(r"\D", "", p)
        if p.startswith("+91"):
            national = national[2:]
        if national.startswith(TOLL_FREE_PREFIXES):
            continue
        if not p.startswith("+91"):  # this app looks for Indian dealers
            continue
        if not _region_matches(p, context):  # e.g. a Bangalore landline on an Ambala shop = routing number
            continue
        kept.append((0 if (len(national) == 10 and national[0] in "6789") else 1, p))
    return [p for _, p in sorted(kept, key=lambda x: x[0])][:MAX_PHONES]


STRONG_DEALER_WORDS = ("dealer", "distributor", "authorized", "authorised", "reseller", "showroom", "stockist", "retailer")
# Words many Indian shops use instead of "dealer". Accepted only when the page does not look like a factory or exporter.
WEAK_DEALER_WORDS = ("supplier", "trader", "traders", "trading", "wholesale", "wholesaler", "seller", "sales and service",
                     "sales & service", "sales service", "service centre", "service center", "authorized service")
SELLING_WORDS = ("sales", "shop", "store", "buy", "price", "enterprise", "enterprises", "agency", "installation",
                 "service", "services", "repair", "amc", "solutions", "systems", "cooling", "electronics", "electricals")
MAKER_WORDS = re.compile(r"manufactur|exporter|export house|oem|factory", re.I)
FOREIGN_WORDS = re.compile(
    r"\b(usa|u\.s\.a?|united states|america|uk|united kingdom|england|canada|australia|dubai|uae|china|"
    r"pakistan|nigeria|singapore|malaysia|new york|texas|california|arizona|florida|phoenix|los angeles|"
    r"london|toronto|sydney|shandong|guangdong|shenzhen|miami|naples|tampa|atlanta|houston|dallas|chicago)\b", re.I)
US_ZIP_RE = re.compile(r",\s*[A-Z]{2}\s+\d{5}(?:-\d{4})?\b")  # ", FL 33166"
INDIA_PLACES = (
    "india", "mumbai", "delhi", "bangalore", "bengaluru", "hyderabad", "chennai", "kolkata", "pune", "ahmedabad",
    "surat", "jaipur", "lucknow", "kanpur", "nagpur", "indore", "bhopal", "patna", "chandigarh", "mohali",
    "gurgaon", "gurugram", "noida", "ghaziabad", "faridabad", "ludhiana", "amritsar", "vadodara", "rajkot",
    "coimbatore", "kochi", "cochin", "thiruvananthapuram", "visakhapatnam", "bhubaneswar", "ranchi", "raipur",
    "guwahati", "dehradun", "haridwar", "rishikesh", "roorkee", "haldwani", "rudrapur", "kashipur", "agra", "varanasi", "meerut", "nashik", "thane", "madurai", "vijayawada",
    "maharashtra", "gujarat", "rajasthan", "punjab", "haryana", "uttar pradesh", "madhya pradesh", "bihar",
    "karnataka", "tamil nadu", "telangana", "andhra pradesh", "kerala", "odisha", "west bengal", "jharkhand",
    "chhattisgarh", "uttarakhand", "assam", "himachal", "goa",
)
INDIA_PIN_RE = re.compile(r"\b[1-9]\d{5}\b")
# A brand or maker looking FOR dealers is a competitor, not a dealer we can sell to.
RECRUITING_DEALERS = re.compile(
    r"become (a |an |our )?(authori[sz]ed )?(dealer|distributor)|dealer(ship)? (enquiry|inquiry|opportunit|wanted|required)|"
    r"distributor(ship)? (enquiry|inquiry|opportunit|wanted|required)|(join|apply for) (our )?(dealer|distributor)|"
    r"(dealers?|distributors?) (are )?wanted|franchise (enquiry|inquiry|opportunit)|dealer network (enquiry|inquiry)", re.I)

NOT_A_DEALER = re.compile(
    r"market research|research report|consulting|stock exchange|\bblog\b|news|lead generation|b2b contact|"
    r"contact database|email finder|sales intelligence|prospecting|\bcrm\b|saas", re.I)


def has_india_signal(profile: dict, snippet: str, host: str, location: str | None) -> bool:
    """Clear proof the business is in India: a GSTIN, an Indian address or PIN, a .in site, or an Indian place name.
    Needed because a US number such as 925-578-3293 looks like an Indian mobile once '+91' is put in front."""
    if profile.get("gstins"):
        return True
    if host.endswith(".in"):
        return True
    address = profile.get("address", "") or ""
    if re.search(r",\s*IN\s*$", address.strip()) or INDIA_PIN_RE.search(address):
        return True
    text = " ".join([profile.get("name", ""), profile.get("description", ""), address, snippet]).lower()
    return any(re.search(r"\b" + re.escape(place) + r"\b", text) for place in INDIA_PLACES)


def looks_foreign_or_unrelated(profile: dict, snippet: str) -> bool:
    """True for pages from other countries (US address, 'Los Angeles'...) or research / news sites."""
    address = profile.get("address", "") or ""
    tail = re.search(r",\s*([A-Z]{2})\s*$", address.strip())
    if (tail and tail.group(1) != "IN") or US_ZIP_RE.search(address):
        return True
    text = " ".join([profile.get("name", ""), profile.get("description", ""), address, snippet])
    return bool(FOREIGN_WORDS.search(text) or NOT_A_DEALER.search(text))


def is_dealer_page(profile: dict, snippet: str, category: str) -> bool:
    """A real dealer lead must mention the product AND a dealer-type word (dealer, distributor, supplier...)."""
    text = " ".join([profile.get("name", ""), profile.get("description", ""), snippet]).lower()
    if not mentions_category(text, category):
        return False
    if RECRUITING_DEALERS.search(text):
        return False
    if any(word in text for word in STRONG_DEALER_WORDS):
        return True
    if MAKER_WORDS.search(text):
        return False
    # Not a maker: a business that sells, installs or services the product is a reasonable lead.
    return any(word in text for word in WEAK_DEALER_WORDS + SELLING_WORDS)


def score_lead(profile: dict, snippet: str, category: str) -> int:
    text = " ".join([profile.get("name", ""), profile.get("description", ""), snippet]).lower()
    score = 0
    if mentions_category(text, category):
        score += 2
    if any(word in text for word in DEALER_WORDS):
        score += 2
    score += 1 if profile.get("emails") else 0
    score += 1 if profile.get("phones") else 0
    return score


def _is_enough(profile: dict) -> bool:
    """The first page already gave a phone and an address or GSTIN: no need to read the home page as well."""
    return bool(profile.get("phones")) and bool(profile.get("address") or profile.get("gstins"))


def merge_profiles(base: dict, extra: dict) -> None:
    """Add what a second page of the same site found, without losing what the first page found."""
    for key, limit in (("emails", 10), ("phones", 10), ("gstins", 3)):
        have = base.get(key, [])
        base[key] = (have + [x for x in extra.get(key, []) if x not in have])[:limit]
    for key in ("name", "description", "logo_url", "address"):
        base[key] = base.get(key) or extra.get(key, "")
    for label, link in extra.get("social_links", {}).items():
        base.setdefault("social_links", {}).setdefault(label, link)
    base["products"] = base.get("products") or extra.get("products", [])


def _pipeline(db, job: DiscoveryJob, stop=None) -> None:
    t0 = time.monotonic()
    source = scrape_seller(job.source_url, deadline=time.monotonic() + 25)
    log.info("job %s: company site read in %.1fs", job.id, time.monotonic() - t0)
    category = (job.category or infer_category(source)).strip()
    if not category:
        raise ScrapeError("Could not work out the product category. Please send 'category' yourself.")
    job.category = category
    db.commit()

    location = normalize_location(job.location)
    own_host = host_of(job.source_url)
    seen, candidates = set(), []
    queries = build_queries(category, location)[: max(queries_needed(job.max_dealers), min(5, len(split_keywords(category))))]
    qpool = ThreadPoolExecutor(max_workers=len(queries))  # the searches run side by side, results stay in order
    qfutures = [(q, qpool.submit(search_web, q, 20, BLOCKED_DOMAINS)) for q in queries]
    found_by_query, search_error = [], None
    try:
        for q, fut in qfutures:
            try:
                found_by_query.append((q, fut.result(timeout=SEARCH_WAIT_SECONDS)))
            except SearchError as exc:
                search_error = search_error or exc
            except Exception:
                log.warning("job %s: search '%s' failed or timed out", job.id, q)
    finally:
        qpool.shutdown(wait=False, cancel_futures=True)
    if not found_by_query and search_error:
        raise search_error
    log.info("job %s: web search done in %.1fs", job.id, time.monotonic() - t0)
    for query, results in found_by_query:
        for item in results:
            host = host_of(item["url"])
            if not host or host in seen or is_blocked(host) or host == own_host or host.endswith("." + own_host):
                continue
            seen.add(host)
            candidates.append({**item, "host": host, "query": query})

    known = set(db.scalars(select(DealerLead.domain).where(DealerLead.company_id == job.company_id)))
    # Many sites publish no contact or score too low, so look at more sites than the number asked for
    # and stop as soon as enough good dealers are saved.
    fresh = [c for c in candidates if c["host"] not in known][: job.max_dealers * SCAN_FACTOR]

    def work(c):
        parts = urlparse(c["url"])
        origin = f"{parts.scheme}://{parts.netloc}/"
        profile = None
        deadline = time.monotonic() + SITE_BUDGET_SECONDS
        client = new_client()  # one client for the whole site, so robots.txt is downloaded once
        try:
            for page in dict.fromkeys([c["url"], origin]):  # the listing page itself often holds the phone number
                if profile is not None and (time.monotonic() > deadline or _is_enough(profile)):
                    break
                try:
                    found = scrape_seller(page, client=client, deadline=deadline, gst_page=(page == origin))
                except ScrapeError:
                    continue
                if profile is None:
                    profile = found
                else:
                    merge_profiles(profile, found)
        finally:
            client.close()
        return c, profile

    saved = 0
    why = Counter()  # why sites were left out, shown to the user when fewer dealers than asked were found
    started = time.monotonic()
    pool = ThreadPoolExecutor(max_workers=BATCH_SIZE)
    futures = [pool.submit(work, c) for c in fresh]  # all sites are read side by side; results are used in search order
    try:
        for future in futures:
            if saved >= job.max_dealers or (stop is not None and stop.is_set()):
                break
            left = TIME_BUDGET_SECONDS - (time.monotonic() - started)
            try:
                c, profile = future.result(timeout=max(left, 0.01))
            except FutureTimeout:
                break  # out of time: keep what is saved
            except Exception:
                continue
            why["looked at"] += 1
            if not profile:
                why["page could not be read"] += 1
                continue
            if len(profile["phones"]) >= DIRECTORY_PHONE_COUNT:
                why["directory or blog (too many numbers)"] += 1
                continue
            where = " ".join([profile.get("address", ""), profile.get("name", ""), c["title"], c["snippet"], location or ""])
            profile["phones"] = tidy_phones(profile["phones"], where)
            if not profile["phones"] and not profile.get("emails"):  # need a way to reach them: phone or email
                why["no usable Indian phone or email"] += 1
                continue
            if looks_foreign_or_unrelated(profile, c["title"] + " " + c["snippet"]):
                why["foreign or not a dealer business"] += 1
                continue
            if not gstin_state_matches(profile.get("gstins", []), location):
                why["GSTIN from another state"] += 1
                continue
            if not has_india_signal(profile, c["title"] + " " + c["snippet"], c["host"], location):
                why["no proof it is in India"] += 1
                continue
            if not is_dealer_page(profile, c["title"] + " " + c["snippet"], category):
                why["does not say dealer / product"] += 1
                continue
            score = score_lead(profile, c["title"] + " " + c["snippet"], category)
            if score < MIN_SCORE:
                why["score too low"] += 1
                continue
            db.add(DealerLead(
                company_id=job.company_id, job_id=job.id,
                name=(profile["name"] or c["title"] or c["host"])[:200],
                website=profile["website"], domain=c["host"],
                emails=profile["emails"], phones=profile["phones"], gstins=profile["gstins"],
                address=profile["address"], score=score, source_query=c["query"],
            ))
            db.commit()  # keep every dealer as soon as it is found, even if the search is stopped later
            saved += 1
    finally:
        pool.shutdown(wait=False, cancel_futures=True)  # do not wait for sites still being read
    log.info("job %s: read %s sites, saved %s dealers, total %.1fs", job.id, why["looked at"], saved, time.monotonic() - t0)
    job.found = saved
    if saved < job.max_dealers:
        parts = [f"{n} {reason}" for reason, n in why.most_common() if reason != "looked at"]
        job.error = (f"Looked at {why['looked at']} new websites out of {len(candidates)} found by the search"
                     + (f" ({len(candidates) - len(fresh)} already saved earlier; those without a call result are listed again below). " if len(candidates) > len(fresh) else ". ")
                     + ("Left out: " + "; ".join(parts) + "." if parts else ""))[:1000]


def _run(job_id: int, stop: threading.Event) -> None:
    db = SessionLocal()
    try:
        job = db.get(DiscoveryJob, job_id)
        job.status = "running"
        db.commit()
        try:
            _pipeline(db, job, stop)
            job.status = "done"
        except (ScrapeError, SearchError) as exc:
            db.rollback()
            job = db.get(DiscoveryJob, job_id)
            job.status, job.error = "failed", exc.message
        except Exception:  # never leave a job stuck in "running"
            log.exception("job %s crashed", job_id)
            db.rollback()
            job = db.get(DiscoveryJob, job_id)
            job.status, job.error = "failed", "Unexpected error"
        if stop.is_set():
            return  # the hard limit already closed this job
        job.finished_at = utcnow()
        db.commit()
    finally:
        db.close()


def run_discovery(job_id: int) -> None:
    """Runs in the background after the API has answered 202. A search never runs longer than OVERALL_SECONDS."""
    stop, finished = threading.Event(), threading.Event()

    def target():
        try:
            _run(job_id, stop)
        finally:
            finished.set()

    threading.Thread(target=target, daemon=True).start()
    if finished.wait(OVERALL_SECONDS):
        return
    stop.set()
    log.warning("job %s hit the %ss limit and was closed", job_id, OVERALL_SECONDS)
    db = SessionLocal()
    try:
        job = db.get(DiscoveryJob, job_id)
        if job and job.status in ("queued", "running"):
            n = db.scalar(select(func.count()).select_from(DealerLead).where(DealerLead.job_id == job_id)) or 0
            job.found = n
            job.status = "done" if n else "failed"
            job.error = "The search was stopped after about 3 minutes. " + (
                f"Showing the {n} dealers found so far." if n else "No dealer was found in that time. Please try again, or try a smaller city.")
            job.finished_at = utcnow()
            db.commit()
    finally:
        db.close()
