from shop.catalog import Product
from shop.discounts import apply_percentage


class Cart:
    def __init__(self) -> None:
        self.items: list[Product] = []

    def add(self, product: Product) -> None:
        self.items.append(product)

    def subtotal(self) -> int:
        return sum(item.price_cents for item in self.items)

    def total(self, discount_percent: float = 0) -> int:
        return apply_percentage(self.subtotal(), discount_percent)
