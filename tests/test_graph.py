import pytest

from impacta.graph import parent_packages, resolve_import
from impacta.imports import ImportStatement

KNOWN = {"shop", "shop.money", "shop.utils", "shop.utils.strings", "shop.cart"}


@pytest.mark.parametrize(
    ("statement", "current", "is_package", "expected"),
    [
        (ImportStatement("shop.money"), "shop.cart", False, {"shop.money"}),
        (ImportStatement("os"), "shop.cart", False, set()),
        (ImportStatement("shop.money.helpers"), "shop.cart", False, {"shop.money"}),
        (ImportStatement("shop.money", names=("to_cents",)), "shop.cart", False, {"shop.money"}),
        (ImportStatement("shop", names=("money", "cart")), "x", False, {"shop.money", "shop.cart"}),
        (ImportStatement("shop.utils", names=("slugify",)), "shop.cart", False, {"shop.utils"}),
        (
            ImportStatement("shop", names=("money", "VERSION")),
            "shop.cart",
            False,
            {"shop.money", "shop"},
        ),
        (ImportStatement("shop.money", names=("*",)), "shop.cart", False, {"shop.money"}),
        (ImportStatement("money", names=("x",), level=1), "shop.cart", False, {"shop.money"}),
        (
            ImportStatement("", names=("strings",), level=1),
            "shop.utils",
            True,
            {"shop.utils.strings"},
        ),
        (ImportStatement("", names=("x",), level=3), "shop.cart", False, set()),
        (ImportStatement("requests", names=("get",)), "shop.cart", False, set()),
    ],
)
def test_resolve_import(
    statement: ImportStatement, current: str, is_package: bool, expected: set[str]
) -> None:
    assert resolve_import(statement, current, KNOWN, is_package=is_package) == expected


def test_parent_packages() -> None:
    assert parent_packages("shop.utils.strings", KNOWN) == ["shop", "shop.utils"]
    assert parent_packages("shop", KNOWN) == []
    assert parent_packages("other.module", KNOWN) == []
