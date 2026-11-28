from pathlib import Path
from typing import Any

import pytest

from impacta.discovery import discover_modules
from impacta.graph import DependencyGraph, parent_packages, resolve_import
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


@pytest.fixture
def sample_graph(sample_project: Path) -> DependencyGraph:
    return DependencyGraph.build(sample_project, discover_modules(sample_project, ["src"]))


def test_sample_graph_matches_expected_imports(
    sample_graph: DependencyGraph, expected_graph: dict[str, Any]
) -> None:
    actual = {module: sorted(targets) for module, targets in sample_graph.imports.items()}
    assert actual == expected_graph["modules"]


def test_sample_graph_keeps_type_checking_imports_apart(
    sample_graph: DependencyGraph, expected_graph: dict[str, Any]
) -> None:
    actual = {
        module: sorted(targets)
        for module, targets in sample_graph.type_checking_imports.items()
        if targets
    }
    assert actual == expected_graph["type_checking_imports"]


def test_reverse_edges(sample_graph: DependencyGraph) -> None:
    assert sample_graph.dependents_of("shop.money") == {
        "shop.catalog",
        "shop.discounts",
        "shop.checkout",
    }
    assert sample_graph.dependents_of("shop.checkout") == set()
    assert sample_graph.imports_of("shop.cart") == {"shop.catalog", "shop.discounts"}


def test_unknown_module_has_no_edges(sample_graph: DependencyGraph) -> None:
    assert sample_graph.imports_of("nope") == set()
    assert sample_graph.dependents_of("nope") == set()


def test_self_imports_are_ignored(tmp_path: Path) -> None:
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("from pkg import VERSION\nVERSION = '1'\n")
    graph = DependencyGraph.build(tmp_path, discover_modules(tmp_path, ["."]))
    assert graph.imports_of("pkg") == set()
