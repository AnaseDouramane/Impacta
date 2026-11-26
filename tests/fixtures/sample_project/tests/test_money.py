from shop.money import format_price, to_cents


def test_to_cents_rounds() -> None:
    assert to_cents(19.999) == 2000


def test_format_price() -> None:
    assert format_price(1250) == "€12.50"
