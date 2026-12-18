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
