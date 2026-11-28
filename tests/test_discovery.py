from pathlib import Path, PurePosixPath
from typing import Any

import pytest

from impacta.discovery import Module, discover_modules, module_for_path, module_name


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("shop/money.py", "shop.money"),
        ("shop/__init__.py", "shop"),
        ("shop/utils/strings.py", "shop.utils.strings"),
        ("setup.py", "setup"),
        ("shop/data/rates.json", None),
        ("shop/my-module.py", None),
        ("__init__.py", None),
    ],
)
def test_module_name(path: str, expected: str | None) -> None:
    assert module_name(PurePosixPath(path)) == expected


def test_discovers_sample_project_modules(
    sample_project: Path, expected_graph: dict[str, Any]
) -> None:
    modules = discover_modules(sample_project, ["src"])
    assert set(modules) == set(expected_graph["modules"])
    assert modules["shop.money"] == Module("shop.money", PurePosixPath("src/shop/money.py"))
    assert modules["shop.utils"].is_package
    assert modules["shop.utils"].path == PurePosixPath("src/shop/utils/__init__.py")


def test_skips_caches_and_hidden_directories(tmp_path: Path) -> None:
    for path in ["pkg/__init__.py", "pkg/__pycache__/x.py", "pkg/.hidden/y.py", "pkg/ok.py"]:
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("")
    assert set(discover_modules(tmp_path, ["."])) == {"pkg", "pkg.ok"}


def test_missing_source_path_is_ignored(tmp_path: Path) -> None:
    assert discover_modules(tmp_path, ["src"]) == {}


@pytest.mark.parametrize(
    ("path", "sources", "expected"),
    [
        ("src/shop/money.py", ["src"], "shop.money"),
        ("src/shop/__init__.py", ["src"], "shop"),
        ("tests/test_money.py", ["src"], None),
        ("src/shop/data/tax_rates.json", ["src"], None),
        ("shop/money.py", ["."], "shop.money"),
        ("lib/pkg/a.py", ["src", "lib"], "pkg.a"),
    ],
)
def test_module_for_path(path: str, sources: list[str], expected: str | None) -> None:
    assert module_for_path(path, sources) == expected
