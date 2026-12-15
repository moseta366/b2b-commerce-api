"""Shows WHY dealer search saves 0 leads. Does not touch the database.

Run from the project folder:
    python diagnose_discovery.py "air conditioner" Pune https://moseta.in/
"""
import sys
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

from app.discovery import MIN_SCORE, BLOCKED_DOMAINS, build_queries, host_of, is_blocked, score_lead
from app.scraper import ScrapeError, scrape_seller
from app.search import SearchError, search_web


def main(category, location, own_url):
    own = host_of(own_url)
    print(f"Category: {category!r}   City: {location!r}   Own site: {own}\n")

    seen, candidates, dropped = set(), [], []
    for query in build_queries(category, location):
        print(f"SEARCH: {query}")
        try:
            items = search_web(query, 10, BLOCKED_DOMAINS)
        except SearchError as exc:
            print(f"  search failed: {exc.message}")
            continue
        print(f"  Tavily returned {len(items)} results")
        for it in items:
            host = host_of(it["url"])
            if not host:
                continue
            if host in seen:
                continue
            if is_blocked(host) or host == own or host.endswith("." + own):
                dropped.append((host, "blocked or own site"))
                continue
            seen.add(host)
            candidates.append({**it, "host": host})

    print(f"\nKept {len(candidates)} candidate sites, dropped {len(dropped)} (marketplaces and own site).")
    for host, why in dropped:
        print(f"  dropped  {host}  ({why})")
    if not candidates:
        print("\nRESULT: no usable candidates. Try a simpler category, correct city spelling, or a bigger city.")
        return

    def work(c):
        parts = urlparse(c["url"])
        try:
            return c, scrape_seller(f"{parts.scheme}://{parts.netloc}/"), ""
        except ScrapeError as exc:
            return c, None, exc.message
        except Exception as exc:
            return c, None, f"{type(exc).__name__}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(work, candidates[:10]))

    print("\nPER SITE:")
    saved = 0
    for c, profile, err in results:
        if profile is None:
            print(f"  SKIP  {c['host']}: could not scrape ({err})")
            continue
        e, p = len(profile["emails"]), len(profile["phones"])
        if not (e or p):
            print(f"  SKIP  {c['host']}: no email or phone found on the page")
            continue
        score = score_lead(profile, c["title"] + " " + c["snippet"], category)
        if score < MIN_SCORE:
            print(f"  SKIP  {c['host']}: score {score} is below {MIN_SCORE} (emails {e}, phones {p})")
            continue
        saved += 1
        print(f"  SAVE  {c['host']}: score {score}, emails {e}, phones {p}")
    print(f"\nRESULT: {saved} of {len(results)} would be saved.")


if __name__ == "__main__":
    a = sys.argv[1:]
    main(a[0] if len(a) > 0 else "air conditioner", a[1] if len(a) > 1 else "Pune", a[2] if len(a) > 2 else "https://moseta.in/")
