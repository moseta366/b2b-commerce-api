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


from app.scraper import _gst_page, _gstins  # noqa: E402


def test_gstin_written_with_spaces_or_dashes_is_found():
    assert _gstins("GSTIN: 06 CKXPM 8730 L 1Z9 | PAN") == ["06CKXPM8730L1Z9"]
    assert _gstins("GST No. 24-AAGCV5682A-1ZF") == ["24AAGCV5682A1ZF"]
    assert _gstins("gstin 33ABKFA0506E1Z4") == ["33ABKFA0506E1Z4"]


def test_look_alike_gstin_with_wrong_check_digit_is_rejected():
    assert _gstins("GSTIN 06CKXPM8730L1Z8") == []      # last character wrong
    assert _gstins("Order ID 27ABCDE1234F1Z5 shipped") == []


def test_terms_page_is_offered_for_gst_search():
    html = '<a href="/products">Products</a><a href="/terms-and-conditions">Terms</a>'
    assert _gst_page(html, "https://shop.test/", ["https://shop.test/"]) == "https://shop.test/terms-and-conditions"
    assert _gst_page('<a href="https://other.test/terms">x</a>', "https://shop.test/", []) is None


def test_sample_emails_from_templates_are_dropped():
    html = "anna@company.com info@startup.io j.doe@oldco.net sales@realshop.in"
    assert _emails(_soup(html), html) == ["sales@realshop.in"]


from app.scraper import _own_emails  # noqa: E402


def test_text_numbers_used_only_when_site_marks_none():
    marked = '<a href="tel:+919822011223">Call</a> Branch: 98220 99999'
    assert _phones(_soup(marked), marked) == ["+919822011223"]
    plain = "Call us on 98220 11223"
    assert _phones(_soup(plain), plain) == ["+919822011223"]


def test_other_companies_emails_are_dropped():
    emails = ["info@coolshop.in", "partner@othercorp.com", "owner@gmail.com"]
    assert _own_emails(emails, "https://www.coolshop.in/") == ["info@coolshop.in", "owner@gmail.com"]
    assert _own_emails(["x@othercorp.com"], "https://coolshop.in/") == ["x@othercorp.com"]  # nothing own: keep it
