from shop.discounts import apply_fixed, apply_percentage


def test_apply_percentage() -> None:
    assert apply_percentage(1000, 10) == 900


def test_apply_fixed_never_negative() -> None:
    assert apply_fixed(500, 10) == 0
