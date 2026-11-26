from shop.cart import Cart
from shop.catalog import make_product


def test_subtotal() -> None:
    cart = Cart()
    cart.add(make_product("Mug", 10))
    cart.add(make_product("Plate", 5))
    assert cart.subtotal() == 1500


def test_total_with_discount() -> None:
    cart = Cart()
    cart.add(make_product("Mug", 10))
    assert cart.total(discount_percent=20) == 800
