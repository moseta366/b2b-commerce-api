from urllib.parse import urlparse

from app.discovery import BLOCKED_DOMAINS, host_of, is_blocked
from app.scraper import ScrapeError, scrape_seller
from app.search import search_web

results = search_web("air conditioner dealers in Pune", 8, BLOCKED_DOMAINS)
seen = set()
for r in results:
    host = host_of(r["url"])
    if host in seen or is_blocked(host):
        continue
    seen.add(host)
    parts = urlparse(r["url"])
    site = f"{parts.scheme}://{parts.netloc}/"
    emails, phones = [], []
    for page in dict.fromkeys([r["url"], site]):
        try:
            d = scrape_seller(page)
        except ScrapeError as e:
            print("   (skipped", page, "-", e.message + ")")
            continue
        emails += [x for x in d["emails"] if x not in emails]
        phones += [x for x in d["phones"] if x not in phones]
    print("\n" + r["title"][:60])
    print("  site  :", site)
    print("  emails:", emails or "-")
    print("  phones:", phones or "-")
