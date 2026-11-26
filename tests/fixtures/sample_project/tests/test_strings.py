from shop.utils.strings import slugify


def test_slugify() -> None:
    assert slugify("  Blue Mug (XL) ") == "blue-mug-xl"
