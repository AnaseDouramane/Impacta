from shop.cart import Cart
from shop.catalog import make_product
from shop.checkout import receipt, total_with_tax


def _cart() -> Cart:
    cart = Cart()
    cart.add(make_product("Mug", 10))
    return cart


def test_total_with_tax() -> None:
    assert total_with_tax(_cart(), "IT") == 1220


def test_receipt() -> None:
    assert receipt(_cart(), "DE") == "Total: €11.90"
