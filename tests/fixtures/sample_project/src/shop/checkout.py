from typing import TYPE_CHECKING

from shop.config import tax_rate
from shop.money import format_price

if TYPE_CHECKING:
    from shop.cart import Cart


def total_with_tax(cart: "Cart", country: str) -> int:
    subtotal = cart.total()
    return subtotal + round(subtotal * tax_rate(country) / 100)


def receipt(cart: "Cart", country: str) -> str:
    return f"Total: {format_price(total_with_tax(cart, country))}"
