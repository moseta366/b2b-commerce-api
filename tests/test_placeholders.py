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


from app.scraper import _address_from_text, extract_profile  # noqa: E402


def test_address_found_in_plain_text():
    text = "Welcome to our shop. Address: Top Floor, SCO 74, Gillco Valley, Kharar, Mohali, Punjab 140301 Call us today"
    assert _address_from_text(text).startswith("Top Floor, SCO 74")
    assert "140301" in _address_from_text(text)


def test_random_number_is_not_an_address():
    assert _address_from_text("Order no 560001 shipped today. Thanks, team") == ""


def test_extract_profile_uses_text_address():
    html = "<html><body><p>Contact: House 149, Backside Gurudwara Sabha, Zirakpur, Mohali 140603</p></body></html>"
    assert "Zirakpur" in extract_profile(html, "https://x.test/")["address"]
