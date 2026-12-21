"""Safe, polite scraper for public seller websites (business info only).

Safety rules built in:
- only http/https on ports 80/443, no embedded credentials
- SSRF guard: every hostname (and every redirect hop) must resolve to a public IP
- respects robots.txt, identifies itself with a bot User-Agent
- 10 s timeout, max 3 redirects, max 2 MB of HTML, HTML pages only
"""
import ipaddress
import time
import json
import re
import socket
from urllib.parse import unquote, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup

BOT_NAME = "B2BCommerceBot"
USER_AGENT = f"{BOT_NAME}/1.0"
MAX_BYTES = 2_000_000
TIMEOUT = 7.0
MAX_REDIRECTS = 3
ALLOWED_PORTS = {None, 80, 443}


class ScrapeError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


# ---------------------------------------------------------------- SSRF guard
def _blocked(ip_str: str) -> bool:
    ip = ipaddress.ip_address(ip_str.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_public_url(url: str) -> str:
    parts = urlparse(url.strip())
    if parts.scheme not in ("http", "https"):
        raise ScrapeError("Only http and https URLs are allowed")
    if not parts.hostname:
        raise ScrapeError("URL has no host name")
    if parts.username or parts.password:
        raise ScrapeError("URLs with embedded credentials are not allowed")
    try:
        port = parts.port
    except ValueError:
        raise ScrapeError("Invalid port in URL")
    if port not in ALLOWED_PORTS:
        raise ScrapeError("Only ports 80 and 443 are allowed")
    try:
        infos = socket.getaddrinfo(
            parts.hostname, port or (443 if parts.scheme == "https" else 80), type=socket.SOCK_STREAM
        )
    except socket.gaierror:
        raise ScrapeError("Could not resolve the website address", 502)
    for info in infos:
        if _blocked(info[4][0]):
            raise ScrapeError("This address is not allowed")
    return url


# ------------------------------------------------------------------ fetching
def new_client() -> httpx.Client:
    return httpx.Client(
        timeout=TIMEOUT,
        follow_redirects=False,  # we follow redirects ourselves, re-checking every hop
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,text/plain"},
    )


def _fetch(url: str, allowed_types: tuple, client: httpx.Client):
    """Returns (status_code, final_url, text). Text is empty for status >= 400."""
    current = validate_public_url(url)
    for _ in range(MAX_REDIRECTS + 1):
        try:
            with client.stream("GET", current) as resp:
                if resp.is_redirect:
                    location = resp.headers.get("location")
                    if not location:
                        raise ScrapeError("Website sent an invalid redirect", 502)
                    current = validate_public_url(urljoin(current, location))
                    continue
                if resp.status_code >= 400:
                    return resp.status_code, current, ""
                ctype = resp.headers.get("content-type", "").lower()
                if not any(t in ctype for t in allowed_types):
                    raise ScrapeError("URL does not point to a web page", 415)
                body = bytearray()
                for chunk in resp.iter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_BYTES:
                        break
                encoding = resp.encoding or "utf-8"
                status = resp.status_code
        except httpx.HTTPError:
            raise ScrapeError("Could not reach the website", 502)
        data = bytes(body[:MAX_BYTES])
        try:
            text = data.decode(encoding, errors="replace")
        except LookupError:
            text = data.decode("utf-8", errors="replace")
        return status, current, text
    raise ScrapeError("Too many redirects", 502)


def allowed_by_robots(url: str, client: httpx.Client) -> bool:
    """robots.txt is downloaded once per website and client (it used to be downloaded again for every page)."""
    p = urlparse(url)
    cache = getattr(client, "_robots_cache", None)
    if cache is None:
        cache = {}
        try:
            client._robots_cache = cache
        except AttributeError:
            pass  # a client that cannot carry the cache: just fetch every time
    rule = cache.get(p.netloc)
    if rule is None:
        try:
            status, _, text = _fetch(f"{p.scheme}://{p.netloc}/robots.txt", ("text/",), client)
        except ScrapeError:
            return True  # the real fetch below will report any real problem
        if status >= 500:
            rule = False
        elif status >= 400:
            rule = True  # no robots.txt
        else:
            rule = RobotFileParser()
            rule.parse(text.splitlines())
        cache[p.netloc] = rule
    return rule if isinstance(rule, bool) else rule.can_fetch(BOT_NAME, url)


def fetch_page(url: str, client: httpx.Client):
    if not allowed_by_robots(url, client):
        raise ScrapeError("This website's robots.txt does not allow automated access", 403)
    status, final_url, text = _fetch(url, ("text/html", "application/xhtml"), client)
    if status >= 400:
        raise ScrapeError(f"Website returned status {status}", 502)
    return final_url, text


# ---------------------------------------------------------------- extraction
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js")
INDIAN_MOBILE_RE = re.compile(r"(?<!\d)(?:\+91[\s-]?|0)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
INTL_PHONE_RE = re.compile(r"(?<![\w+])\+\d{1,3}[\s-]?\(?\d{2,5}\)?[\s-]?\d{3,5}[\s-]?\d{3,5}(?!\d)")
AT_RE = re.compile(r"\s*[\[\(]\s*at\s*[\]\)]\s*", re.I)
DOT_RE = re.compile(r"\s*[\[\(]\s*dot\s*[\]\)]\s*", re.I)
GSTIN_RE = re.compile(r"\b(\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z])\b")
WHATSAPP_RE = re.compile(r"whatsapp\.com/send/?\?(?:[^#]*?&)?phone=(?:\+|%2[Bb])?(\d{8,15})|wa\.me/(?:\+|%2[Bb])?(\d{8,15})", re.I)
ORG_TYPES = {"Organization", "Corporation", "LocalBusiness", "OnlineStore", "Store", "Manufacturer", "ProfessionalService"}
SOCIAL_HOSTS = {
    "linkedin.com": "linkedin", "facebook.com": "facebook", "instagram.com": "instagram",
    "twitter.com": "twitter", "x.com": "twitter", "youtube.com": "youtube", "wa.me": "whatsapp",
    "indiamart.com": "indiamart", "tradeindia.com": "tradeindia",
}


def _clean(value, limit: int = 500) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", value).strip()[:limit]


def _first_url(value, base_url: str) -> str:
    if isinstance(value, list):
        value = value[0] if value else ""
    if isinstance(value, dict):
        value = value.get("url") or value.get("contentUrl") or ""
    url = urljoin(base_url, value) if isinstance(value, str) and value else ""
    return url if urlparse(url).scheme in ("http", "https") else ""


def _types(node: dict) -> set:
    t = node.get("@type", [])
    return {t} if isinstance(t, str) else {x for x in t if isinstance(x, str)}


def _ld_nodes(soup):
    def walk(node):
        if isinstance(node, list):
            for n in node:
                yield from walk(n)
        elif isinstance(node, dict):
            yield node
            for key in ("@graph", "itemListElement", "item"):
                if key in node:
                    yield from walk(node[key])

    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            yield from walk(json.loads(tag.string or tag.get_text() or ""))
        except (ValueError, TypeError):
            continue


def _address_from(value) -> str:
    if isinstance(value, str):
        return _clean(value, 300)
    if isinstance(value, dict):
        country = value.get("addressCountry")
        if isinstance(country, dict):
            country = country.get("name")
        pieces = [value.get("streetAddress"), value.get("addressLocality"), value.get("addressRegion"),
                  value.get("postalCode"), country]
        return _clean(", ".join(p for p in pieces if isinstance(p, str) and p), 300)
    return ""


def _cf_decode(hexstr: str) -> str:
    """Cloudflare 'email protection' hides addresses as hex; this turns them back into text."""
    try:
        key = int(hexstr[:2], 16)
        return "".join(chr(int(hexstr[i:i + 2], 16) ^ key) for i in range(2, len(hexstr), 2))
    except ValueError:
        return ""


# Sample / placeholder contacts that templates leave behind (info@yoursite.com, 1234567890 ...)
PLACEHOLDER_EMAIL_DOMAINS = {
    "yoursite.com", "yourdomain.com", "yourcompany.com", "yourwebsite.com", "domain.com",
    "example.com", "example.org", "example.net", "email.com", "test.com", "sample.com", "mysite.com",
    "company.com", "startup.io", "oldco.net", "acme.com", "mycompany.com", "yourbusiness.com",
}
PLACEHOLDER_EMAIL_USERS = {"your", "yourname", "name", "username", "user", "email", "youremail", "test", "sample",
                           "john.doe", "j.doe", "jane.doe", "johndoe", "anna"}


FREE_MAIL = {"gmail.com", "yahoo.com", "yahoo.in", "yahoo.co.in", "outlook.com", "hotmail.com", "rediffmail.com",
             "aol.com", "ymail.com", "live.com", "icloud.com"}


def _own_emails(emails: list, base_url: str) -> list:
    """Keep the site's own addresses (info@theirshop.com) and personal mail (gmail ...); drop other companies' addresses
    found on the page (partners, testimonials). If nothing matches, keep everything rather than lose the contact."""
    host = (urlparse(base_url).hostname or "").lower().removeprefix("www.")
    if not host:
        return emails
    def mine(e):
        domain = e.rsplit("@", 1)[-1]
        return domain in FREE_MAIL or domain == host or domain.endswith("." + host) or host.endswith("." + domain)
    kept = [e for e in emails if mine(e)]
    return kept or emails


def _is_placeholder_email(e: str) -> bool:
    user, _, domain = e.partition("@")
    return domain in PLACEHOLDER_EMAIL_DOMAINS or user in PLACEHOLDER_EMAIL_USERS


try:  # Google's phone-number rules: rejects numbers that cannot exist (wrong length, bad prefix)
    import phonenumbers
except ImportError:  # the app still works without it, just without this extra check
    phonenumbers = None


def _is_valid_phone(number: str) -> bool:
    """number looks like +919822011223 or an international +44... number."""
    if phonenumbers is None:
        return True
    try:
        return phonenumbers.is_valid_number(phonenumbers.parse(number, "IN"))
    except phonenumbers.NumberParseException:
        return False


def _is_placeholder_phone(digits: str) -> bool:
    """True for obvious dummy numbers: 1234567890, 1234567920, 0123456789, 0000000000, 9999999999."""
    return digits.startswith(("123456", "012345")) or bool(re.search(r"(\d)\1{7,}", digits))


PIN_RE = re.compile(r"\b[1-9]\d{2}\s?\d{3}\b")
ADDRESS_LABEL_RE = re.compile(
    r"(?:registered office|corporate office|head office|office address|our address|address|visit us)\s*[:\-]?\s*", re.I)


def _address_from_text(text: str) -> str:
    """Fallback when a site has no structured address: the text just before an Indian PIN code (6 digits).
    Needs a few comma-separated parts so a random number is not taken for an address."""
    flat = re.sub(r"\s+", " ", text)
    for m in PIN_RE.finditer(flat):
        window = flat[max(0, m.start() - 160): m.end()]
        labels = list(ADDRESS_LABEL_RE.finditer(window))
        if labels:
            window = window[labels[-1].end():]
        else:  # no label: start after the last sentence break or pipe
            window = re.split(r"[.|•·]\s", window)[-1]
        window = window.strip(" ,:-")
        if window.count(",") >= 2 and len(window) >= 20 and re.search(r"[A-Za-z]{3}", window):
            return window[:300]
    return ""


def _emails(soup, text: str) -> list:
    found = [unquote(a["href"][7:]).split("?")[0] for a in soup.select('a[href^="mailto:"]')]
    found += [_cf_decode(t["data-cfemail"]) for t in soup.select("[data-cfemail]")]
    found += [_cf_decode(a["href"].split("#", 1)[1]) for a in soup.select('a[href*="email-protection#"]')]
    found += EMAIL_RE.findall(DOT_RE.sub(".", AT_RE.sub("@", text)))
    out = []
    for e in found:
        e = e.strip().strip(".,;:").lower()
        if EMAIL_RE.fullmatch(e) and not e.endswith(IMAGE_EXT) and not _is_placeholder_email(e) and e not in out:
            out.append(e)
    return out[:10]


def _ld_contacts(org: dict):
    """Email and telephone that a site lists in its structured data (JSON-LD), including contactPoint."""
    emails, phones = [], []
    nodes = [org]
    cp = org.get("contactPoint")
    nodes += [c for c in (cp if isinstance(cp, list) else [cp]) if isinstance(c, dict)]
    for n in nodes:
        for key, bucket in (("email", emails), ("telephone", phones)):
            v = n.get(key)
            for item in (v if isinstance(v, list) else [v]):
                if isinstance(item, str) and item.strip():
                    bucket.append(item.strip().replace("mailto:", "").replace("tel:", ""))
    return emails, phones


def _phones(soup, text: str, extra_raw=()) -> list:
    """Numbers the site marks itself (a 'call' link, WhatsApp link, structured data) are trusted first.
    Numbers that only appear somewhere in the page text are used only when the site marks none, because
    page text also holds unrelated numbers (other branches, reference numbers, partners)."""
    marked = [unquote(a["href"][4:]) for a in soup.select('a[href^="tel:"]')]
    marked += [m.group(1) or m.group(2) for a in soup.find_all("a", href=True)
               for m in [WHATSAPP_RE.search(a["href"])] if m]
    marked += list(extra_raw)
    found = _clean_numbers(marked)
    if found:
        return found[:10]
    in_text = [m.group(0) for m in INDIAN_MOBILE_RE.finditer(text)]
    in_text += [m.group(0) for m in INTL_PHONE_RE.finditer(text)]
    return _clean_numbers(in_text)[:10]


def _clean_numbers(raw) -> list:
    seen, out = set(), []
    for p in raw:
        d = re.sub(r"\D", "", p)
        if len(d) == 12 and d.startswith("91"):
            d = d[2:]
        elif len(d) == 11 and d.startswith("0"):
            d = d[1:]
        if len(d) < 8 or len(d) > 15 or d in seen or _is_placeholder_phone(d):
            continue
        shown = "+91" + d if len(d) == 10 else ("+" + d if p.strip().startswith("+") else d)
        if not _is_valid_phone(shown if shown.startswith("+") else "+" + shown):
            continue
        seen.add(d)
        out.append(shown)
    return out


GST_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
# "GSTIN: 06 CKXPM 8730 L 1Z9", "GST No. 06-CKXPM8730L-1Z9": the number written with spaces or dashes after a GST label
GST_LABEL_RE = re.compile(r"GST(?:IN|\s*(?:No|Number|Reg\w*)\b\.?)?\s*[:#\-\u2013]?\s*([0-9A-Za-z][0-9A-Za-z \-]{14,24})", re.I)


def _gst_checksum_ok(g: str) -> bool:
    """The 15th character of a real GSTIN is a check digit, so look-alike numbers are rejected."""
    total = 0
    for i, ch in enumerate(g[:14]):
        v = GST_CHARS.index(ch) * (1 if i % 2 == 0 else 2)
        total += v // 36 + v % 36
    return GST_CHARS[(36 - total % 36) % 36] == g[14]


def _gstins(text: str) -> list:
    found = list(GSTIN_RE.findall(text))
    for m in GST_LABEL_RE.finditer(text):
        cleaned = re.sub(r"[\s\-]", "", m.group(1)).upper()[:15]
        if GSTIN_RE.fullmatch(cleaned):
            found.append(cleaned)
    out = []
    for g in found:
        if 1 <= int(g[:2]) <= 38 and _gst_checksum_ok(g) and g not in out:  # state code + check digit
            out.append(g)
    return out[:3]


def _social(soup, base_url: str, same_as) -> dict:
    links = [urljoin(base_url, a["href"]) for a in soup.find_all("a", href=True)]
    links += [s for s in (same_as if isinstance(same_as, list) else [same_as]) if isinstance(s, str)]
    out = {}
    for link in links:
        host = (urlparse(link).hostname or "").lower().removeprefix("www.")
        if "/share" in link or "sharer" in link:
            continue
        for domain, label in SOCIAL_HOSTS.items():
            if host == domain or host.endswith("." + domain):
                out.setdefault(label, link)
    return out


def _products(ld_nodes, base_url: str) -> list:
    products = []
    for n in ld_nodes:
        if "Product" not in _types(n):
            continue
        offers = n.get("offers")
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        offers = offers if isinstance(offers, dict) else {}
        price = offers.get("price", offers.get("lowPrice"))
        brand = n.get("brand")
        products.append({
            "name": _clean(n.get("name"), 200),
            "description": _clean(n.get("description"), 300),
            "sku": _clean(n.get("sku"), 64),
            "brand": _clean(brand.get("name") if isinstance(brand, dict) else brand, 100),
            "price": str(price) if price not in (None, "") else "",
            "currency": _clean(offers.get("priceCurrency"), 3),
            "image": _first_url(n.get("image"), base_url),
            "url": _first_url(n.get("url"), base_url),
        })
        if len(products) >= 20:
            break
    return [p for p in products if p["name"]]


def extract_profile(html: str, base_url: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    ld_nodes = list(_ld_nodes(soup))  # read JSON-LD before scripts are removed
    org = next((n for n in ld_nodes if _types(n) & ORG_TYPES), {})
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = soup.get_text(" ")

    def meta(**attrs):
        tag = soup.find("meta", attrs=attrs)
        return _clean(tag.get("content", "")) if tag else ""

    title = _clean(soup.title.get_text()) if soup.title else ""
    icon = soup.find("link", rel=lambda r: r and any("icon" in x.lower() for x in (r if isinstance(r, list) else [r])))
    address_tag = soup.find("address")
    parsed = urlparse(base_url)
    ld_emails, ld_phones = _ld_contacts(org)
    emails = _emails(soup, text)
    emails += [e.lower() for e in ld_emails if e.lower() not in emails and EMAIL_RE.fullmatch(e.lower()) and not _is_placeholder_email(e.lower())]

    return {
        "name": _clean(org.get("name"), 200) or meta(property="og:site_name") or meta(property="og:title") or title,
        "description": _clean(org.get("description"), 500) or meta(name="description") or meta(property="og:description"),
        "website": _first_url(org.get("url"), base_url) or f"{parsed.scheme}://{parsed.netloc}",
        "logo_url": _first_url(org.get("logo"), base_url) or _first_url(meta(property="og:image"), base_url)
        or (_first_url(icon.get("href"), base_url) if icon else ""),
        "address": _address_from(org.get("address")) or (_clean(address_tag.get_text(" "), 300) if address_tag else "")
        or _address_from_text(text),
        "emails": _own_emails(emails, base_url)[:10],
        "phones": _phones(soup, text, ld_phones),
        "gstins": _gstins(text),
        "social_links": _social(soup, base_url, org.get("sameAs", [])),
        "products": _products(ld_nodes, base_url),
    }


def _extra_pages(html: str, base_url: str, limit: int = 2) -> list:
    """Same-site pages likely to hold contact details: a 'contact' link, an 'about' link,
    and, when the site has no contact link, the usual /contact and /contact-us addresses."""
    soup = BeautifulSoup(html, "html.parser")
    host = urlparse(base_url).hostname
    out = []
    for keyword in ("contact", "about"):
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if href.startswith(("#", "mailto:", "tel:", "javascript:")):
                continue
            target = urljoin(base_url, href).split("#")[0]
            if urlparse(target).hostname != host or target == base_url or target in out:
                continue
            if keyword in (a.get_text(" ") + " " + href).lower():
                out.append(target)
                break
    if not any("contact" in t.lower() for t in out):
        root = f"{urlparse(base_url).scheme}://{urlparse(base_url).netloc}"
        out += [t for t in (root + "/contact", root + "/contact-us") if t != base_url and t not in out]
    return out[:limit]


GST_PAGE_WORDS = ("terms", "privacy", "policy", "legal", "gst", "disclaimer", "refund")


def _gst_page(html: str, base_url: str, skip: list):
    """One more same-site page that often prints the GSTIN (terms, privacy, policy ...), used only when none was found."""
    soup = BeautifulSoup(html, "html.parser")
    host = urlparse(base_url).hostname
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        target = urljoin(base_url, href).split("#")[0]
        if urlparse(target).hostname != host or target == base_url or target in skip:
            continue
        if any(w in (a.get_text(" ") + " " + href).lower() for w in GST_PAGE_WORDS):
            return target
    return None


def _extra_page(html: str, base_url: str):
    """The single best extra page (kept for older callers and tests)."""
    pages = _extra_pages(html, base_url, limit=1)
    return pages[0] if pages else None


def _merge(base: dict, extra: dict) -> None:
    for key, limit in (("emails", 10), ("phones", 10), ("gstins", 3)):
        base[key] = (base[key] + [x for x in extra[key] if x not in base[key]])[:limit]
    for key in ("name", "description", "logo_url", "address"):
        base[key] = base[key] or extra[key]
    for label, link in extra["social_links"].items():
        base["social_links"].setdefault(label, link)
    base["products"] = base["products"] or extra["products"]


def scrape_seller(url: str, client: httpx.Client = None, deadline: float = None, gst_page: bool = True) -> dict:
    """deadline (time.monotonic() value): stop fetching extra pages after it, so one slow site cannot hold up a search."""
    own = client is None
    client = client or new_client()
    try:
        final_url, html = fetch_page(url, client)
        data = extract_profile(html, final_url)
        pages = [final_url]
        for extra in _extra_pages(html, final_url):
            if deadline and time.monotonic() > deadline:
                break
            try:
                extra_final, extra_html = fetch_page(extra, client)
            except ScrapeError:
                continue  # extra pages are optional
            pages.append(extra_final)
            _merge(data, extract_profile(extra_html, extra_final))
        if gst_page and not data["gstins"] and not (deadline and time.monotonic() > deadline):  # last try: a terms / privacy / policy page often prints the GSTIN
            more = _gst_page(html, final_url, pages)
            if more:
                try:
                    more_final, more_html = fetch_page(more, client)
                    pages.append(more_final)
                    _merge(data, extract_profile(more_html, more_final))
                except ScrapeError:
                    pass
        data["pages_scraped"] = pages
        return data
    finally:
        if own:
            client.close()
