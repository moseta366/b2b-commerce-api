from bs4 import BeautifulSoup

from app.scraper import _emails, _phones


def _soup(html):
    return BeautifulSoup(html, "html.parser")


def test_placeholder_emails_are_dropped():
    html = '<a href="mailto:info@yoursite.com">x</a> sales@dssindia.com your@email.com name@example.com'
    assert _emails(_soup(html), html) == ["sales@dssindia.com"]


def test_placeholder_phones_are_dropped():
    text = "Call +91 1234567920 or 0123456789 or 9999999999 or +91 98220 11223"
    assert _phones(_soup(text), text) == ["+919822011223"]


def test_real_contacts_still_found():
    html = '<a href="tel:+919822011223">call</a> contact@realfirm.in'
    assert _emails(_soup(html), html) == ["contact@realfirm.in"]
    assert _phones(_soup(html), html) == ["+919822011223"]


def test_impossible_numbers_are_dropped():
    text = "Call 98220 11223 or +91 98220 1122 or +91 4567 8901"
    assert _phones(_soup(text), text) == ["+919822011223"]
