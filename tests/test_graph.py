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


@pytest.mark.parametrize(
    ("changed", "expected"),
    [
        (
            ["shop.money"],
            {"shop.money", "shop.catalog", "shop.discounts", "shop.cart", "shop.checkout"},
        ),
        (["shop.utils.strings"], {"shop.utils.strings", "shop.utils", "shop.catalog", "shop.cart"}),
        (["shop.config"], {"shop.config", "shop.checkout"}),
        # checkout only imports cart under TYPE_CHECKING, so it is not affected at runtime.
        (["shop.cart"], {"shop.cart"}),
        (["shop.checkout", "shop.config"], {"shop.checkout", "shop.config"}),
        (["not.a.module"], set()),
        ([], set()),
    ],
)
def test_affected_by(sample_graph: DependencyGraph, changed: list[str], expected: set[str]) -> None:
    assert sample_graph.affected_by(changed) == expected


def test_package_init_change_affects_whole_package(sample_graph: DependencyGraph) -> None:
    assert sample_graph.affected_by(["shop"]) == set(sample_graph.modules)
    assert sample_graph.affected_by(["shop.utils"]) == {
        "shop.utils",
        "shop.utils.strings",
        "shop.catalog",
        "shop.cart",
    }


def test_reachable_from_includes_parent_packages(sample_graph: DependencyGraph) -> None:
    assert sample_graph.reachable_from(["shop.catalog"]) == {
        "shop",
        "shop.catalog",
        "shop.money",
        "shop.utils",
        "shop.utils.strings",
    }


def test_cycles_terminate(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("import b\n")
    (tmp_path / "b.py").write_text("import a\n")
    (tmp_path / "c.py").write_text("import a\n")
    graph = DependencyGraph.build(tmp_path, discover_modules(tmp_path, ["."]))
    assert graph.affected_by(["a"]) == {"a", "b", "c"}
    assert graph.reachable_from(["c"]) == {"a", "b", "c"}


def test_reaching_is_reachable_from_turned_around(tmp_path: Path) -> None:
    # Packages, a module next to a folder of the same name, import cycles.
    files = {
        "app/__init__.py": "from app import core\n",
        "app/core.py": "from app.util import helper\n",
        "app/util.py": "import lone\n",
        "app/web/__init__.py": "",
        "app/web/views.py": "from app import core\n",
        "lone.py": "import cycle_a\n",
        "cycle_a.py": "import cycle_b\n",
        "cycle_b.py": "import cycle_a\n",
        "plain.py": "x = 1\n",
        "plain/extra.py": "",
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    graph = DependencyGraph.build(tmp_path, discover_modules(tmp_path, ["."]))
    for target in graph.modules:
        expected = {m for m in graph.modules if target in graph.reachable_from([m])}
        assert graph.reaching([target]) == expected, target
    assert graph.reaching(["not.a.module"]) == set()
