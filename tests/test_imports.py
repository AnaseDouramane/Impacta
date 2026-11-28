import textwrap
from pathlib import Path

import pytest

from impacta.imports import ImportStatement, absolute_module, extract_imports, parse_file


def _imports(source: str) -> list[ImportStatement]:
    return extract_imports(textwrap.dedent(source))


def test_plain_imports() -> None:
    assert _imports("import os\nimport shop.money, shop.cart as c\n") == [
        ImportStatement("os", lineno=1),
        ImportStatement("shop.money", lineno=2),
        ImportStatement("shop.cart", lineno=2),
    ]


def test_from_imports() -> None:
    assert _imports("from shop.money import to_cents, format_price as fp\n") == [
        ImportStatement("shop.money", names=("to_cents", "format_price"), lineno=1)
    ]


def test_relative_imports_keep_their_level() -> None:
    statements = _imports("from .money import to_cents\nfrom .. import utils\n")
    assert statements == [
        ImportStatement("money", names=("to_cents",), level=1, lineno=1),
        ImportStatement("", names=("utils",), level=2, lineno=2),
    ]
    assert all(statement.is_relative for statement in statements)


def test_nested_imports_are_included() -> None:
    source = """
    def load():
        import json
        return json

    try:
        import tomllib
    except ImportError:
        import tomli as tomllib
    """
    assert [statement.module for statement in _imports(source)] == ["json", "tomllib", "tomli"]


def test_star_import() -> None:
    assert _imports("from shop.money import *\n") == [
        ImportStatement("shop.money", names=("*",), lineno=1)
    ]


def test_parse_file_reads_from_disk(sample_project: Path) -> None:
    statements = parse_file(sample_project / "src/shop/cart.py")
    assert [statement.module for statement in statements] == ["shop.catalog", "shop.discounts"]


def test_parse_file_tolerates_syntax_errors(tmp_path: Path) -> None:
    broken = tmp_path / "broken.py"
    broken.write_text("def oops(:\n")
    assert parse_file(broken) == []


def test_parse_file_tolerates_missing_files(tmp_path: Path) -> None:
    assert parse_file(tmp_path / "missing.py") == []


@pytest.mark.parametrize(
    ("module", "level", "current", "is_package", "expected"),
    [
        ("shop.money", 0, "shop.cart", False, "shop.money"),
        ("money", 1, "shop.discounts", False, "shop.money"),
        ("", 1, "shop.discounts", False, "shop"),
        ("strings", 1, "shop.utils", True, "shop.utils.strings"),
        ("money", 2, "shop.utils.strings", False, "shop.money"),
        ("", 2, "shop.utils.strings", False, "shop"),
        ("money", 1, "shop", True, "shop.money"),
        ("x", 2, "shop.money", False, None),
        ("x", 1, "top_level", False, None),
    ],
)
def test_absolute_module(
    module: str, level: int, current: str, is_package: bool, expected: str | None
) -> None:
    statement = ImportStatement(module, level=level)
    assert absolute_module(statement, current, is_package=is_package) == expected
