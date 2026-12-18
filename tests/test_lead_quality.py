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
