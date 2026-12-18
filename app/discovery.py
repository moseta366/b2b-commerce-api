"""Dealer discovery: company URL -> product category -> search -> scrape dealer sites -> store leads.

No automatic emailing or calling happens here; it only finds and stores PUBLIC business
contact details, using the safe scraper (SSRF guard, robots.txt respected).
"""
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

from sqlalchemy import select

from .database import SessionLocal
from .models import DealerLead, DiscoveryJob, utcnow
from .scraper import ScrapeError, scrape_seller
from .search import SearchError, search_web

MIN_SCORE = 3
SCAN_FACTOR = 4          # look at up to 4x the requested number of sites
BATCH_SIZE = 8           # sites scraped per round
TIME_BUDGET_SECONDS = 150  # stop starting new rounds after this long

# Marketplaces, directories, social and news sites: they block bots or are not dealers' own sites.
BLOCKED_DOMAINS = [
    "indiamart.com", "tradeindia.com", "justdial.com", "alibaba.com", "aliexpress.com", "amazon.in",
    "amazon.com", "flipkart.com", "sulekha.com", "olx.in", "exportersindia.com", "made-in-china.com",
    "facebook.com", "instagram.com", "linkedin.com", "youtube.com", "twitter.com", "x.com",
    "pinterest.com", "reddit.com", "quora.com", "wikipedia.org", "medium.com", "google.com",
    "yelp.com", "mapquest.com", "glassdoor.com", "naukri.com", "indeed.com", "zaubacorp.com",
    "go4worldbusiness.com", "tradekey.com", "ec21.com", "ecplaza.net", "yellowpages.in", "asklaila.com",
    "mouthshut.com", "dial4trade.com", "lookingfor.in", "thomasnet.com", "globalsources.com",
    "bulkvyapar.in",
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


def build_queries(category: str, location: str | None) -> list:
    where = f" in {location}" if location else " in India"
    return [
        f"{category} dealers{where}",
        f"{category} distributor wholesale{where}",
        f"authorized {category} dealer{where}",
        f"{category} showroom retailer{where}",
        f"{category} supplier stockist{where}",
    ]


def queries_needed(max_dealers: int) -> int:
    """More dealers wanted -> more search variations (each costs about 1 Tavily credit)."""
    return min(5, 2 + (max(max_dealers, 1) - 1) // 5)


TOLL_FREE_PREFIXES = ("1800", "1860", "1900")
MAX_PHONES = 4          # a real dealer shows a few numbers
DIRECTORY_PHONE_COUNT = 7  # a page with this many numbers is a directory or blog, not a dealer

# Short product names need help: "ac" must not match "account" or "access".
SYNONYMS = {"ac": ("air condition", "air-condition", "hvac"), "acs": ("air condition", "hvac")}


def mentions_category(text: str, category: str) -> bool:
    """Whole-word match for short names (ac), prefix match for longer ones, plus a few synonyms."""
    words = [w.rstrip("s") or w for w in re.findall(r"[a-z]{2,}", category.lower())]
    for w in words:
        pattern = (r"\b" + re.escape(w) + r"\b") if len(w) <= 3 else (r"\b" + re.escape(w))
        if re.search(pattern, text):
            return True
        if any(syn in text for syn in SYNONYMS.get(w, ())):
            return True
    return not words


def tidy_phones(phones: list) -> list:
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
        kept.append((0 if (len(national) == 10 and national[0] in "6789") else 1, p))
    return [p for _, p in sorted(kept, key=lambda x: x[0])][:MAX_PHONES]


STRONG_DEALER_WORDS = ("dealer", "distributor", "authorized", "authorised", "reseller", "showroom", "stockist", "retailer")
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
    "guwahati", "dehradun", "agra", "varanasi", "meerut", "nashik", "thane", "madurai", "vijayawada",
    "maharashtra", "gujarat", "rajasthan", "punjab", "haryana", "uttar pradesh", "madhya pradesh", "bihar",
    "karnataka", "tamil nadu", "telangana", "andhra pradesh", "kerala", "odisha", "west bengal", "jharkhand",
    "chhattisgarh", "uttarakhand", "assam", "himachal", "goa",
)
INDIA_PIN_RE = re.compile(r"\b[1-9]\d{5}\b")
NOT_A_DEALER = re.compile(r"market research|research report|consulting|stock exchange|\bblog\b|news", re.I)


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
    text = " ".join([profile.get("name", ""), profile.get("description", ""), address, snippet, location or ""]).lower()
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
    return mentions_category(text, category) and any(word in text for word in STRONG_DEALER_WORDS)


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


def _pipeline(db, job: DiscoveryJob) -> None:
    source = scrape_seller(job.source_url)
    category = (job.category or infer_category(source)).strip()
    if not category:
        raise ScrapeError("Could not work out the product category. Please send 'category' yourself.")
    job.category = category
    db.commit()

    own_host = host_of(job.source_url)
    seen, candidates = set(), []
    for query in build_queries(category, job.location)[: queries_needed(job.max_dealers)]:
        for item in search_web(query, 20, BLOCKED_DOMAINS):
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
        for page in dict.fromkeys([c["url"], origin]):  # the listing page itself often holds the phone number
            try:
                found = scrape_seller(page)
            except ScrapeError:
                continue
            if profile is None:
                profile = found
            else:
                merge_profiles(profile, found)
        return c, profile

    saved = 0
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=4) as pool:
        for i in range(0, len(fresh), BATCH_SIZE):
            if saved >= job.max_dealers or time.monotonic() - started > TIME_BUDGET_SECONDS:
                break
            for c, profile in pool.map(work, fresh[i : i + BATCH_SIZE]):
                if saved >= job.max_dealers:
                    break
                if not profile:
                    continue
                if len(profile["phones"]) >= DIRECTORY_PHONE_COUNT:
                    continue
                profile["phones"] = tidy_phones(profile["phones"])
                if not profile["phones"]:  # the point is to call dealers: an Indian phone number is required
                    continue
                if looks_foreign_or_unrelated(profile, c["title"] + " " + c["snippet"]):
                    continue
                if not has_india_signal(profile, c["title"] + " " + c["snippet"], c["host"], job.location):
                    continue
                if not is_dealer_page(profile, c["title"] + " " + c["snippet"], category):
                    continue
                score = score_lead(profile, c["title"] + " " + c["snippet"], category)
                if score < MIN_SCORE:
                    continue
                db.add(DealerLead(
                    company_id=job.company_id, job_id=job.id,
                    name=(profile["name"] or c["title"] or c["host"])[:200],
                    website=profile["website"], domain=c["host"],
                    emails=profile["emails"], phones=profile["phones"], gstins=profile["gstins"],
                    address=profile["address"], score=score, source_query=c["query"],
                ))
                saved += 1
    job.found = saved


def run_discovery(job_id: int) -> None:
    """Runs in the background after the API has answered 202."""
    db = SessionLocal()
    try:
        job = db.get(DiscoveryJob, job_id)
        job.status = "running"
        db.commit()
        try:
            _pipeline(db, job)
            job.status = "done"
        except (ScrapeError, SearchError) as exc:
            db.rollback()
            job = db.get(DiscoveryJob, job_id)
            job.status, job.error = "failed", exc.message
        except Exception:  # never leave a job stuck in "running"
            db.rollback()
            job = db.get(DiscoveryJob, job_id)
            job.status, job.error = "failed", "Unexpected error"
        job.finished_at = utcnow()
        db.commit()
    finally:
        db.close()
