from dataclasses import dataclass

from shop.money import to_cents
from shop.utils import slugify


@dataclass(frozen=True)
class Product:
    name: str
    price_cents: int

    @property
    def slug(self) -> str:
        return slugify(self.name)


def make_product(name: str, price: float) -> Product:
    return Product(name=name, price_cents=to_cents(price))
