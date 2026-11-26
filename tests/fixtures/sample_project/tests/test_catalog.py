from shop.catalog import make_product


def test_make_product_converts_price() -> None:
    assert make_product("Mug", 9.5).price_cents == 950


def test_product_slug() -> None:
    assert make_product("Blue Mug", 9.5).slug == "blue-mug"
