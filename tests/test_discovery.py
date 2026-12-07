from pathlib import Path, PurePosixPath
from typing import Any

import pytest

from helpers import GitRepo
from impacta.config import Config
from impacta.discovery import (
    Module,
    discover_modules,
    discover_test_files,
    import_roots,
    is_test_file,
    module_for_path,
    module_name,
)
from impacta.engine import select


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


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("test_money.py", True),
        ("money_test.py", True),
        ("conftest.py", False),
        ("money.py", False),
        ("test_data.json", False),
        ("testing.py", False),
    ],
)
def test_is_test_file(name: str, expected: bool) -> None:
    assert is_test_file(PurePosixPath("tests") / name) is expected


def test_discovers_sample_project_tests(
    sample_project: Path, expected_graph: dict[str, Any]
) -> None:
    tests = discover_test_files(sample_project, ["tests"])
    assert [str(test) for test in tests] == sorted(expected_graph["tests"])


def test_discovers_nested_and_single_file_test_paths(tmp_path: Path) -> None:
    for path in ["tests/unit/test_a.py", "tests/unit/helpers.py", "checks/smoke_test.py"]:
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("")
    tests = discover_test_files(tmp_path, ["tests", "checks/smoke_test.py", "missing"])
    assert tests == [PurePosixPath("checks/smoke_test.py"), PurePosixPath("tests/unit/test_a.py")]


def _flat_project(tmp_path: Path) -> Path:
    for path in ["mypkg/__init__.py", "mypkg/core.py", "mypkg/sub/__init__.py", "mypkg/sub/x.py"]:
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text("", encoding="utf-8")
    (tmp_path / "setup.py").write_text("", encoding="utf-8")
    return tmp_path


def test_a_source_path_that_is_a_package_keeps_its_name(tmp_path: Path) -> None:
    root = _flat_project(tmp_path)
    assert import_roots(root, ["mypkg", "mypkg/sub", "src"]) == (".", "src")
    modules = discover_modules(root, ["mypkg"])
    assert sorted(modules) == ["mypkg", "mypkg.core", "mypkg.sub", "mypkg.sub.x"]
    assert module_for_path("mypkg/sub/x.py", ["mypkg"], root) == "mypkg.sub.x"
    # Files outside the source path are still not modules of the project.
    assert module_for_path("setup.py", ["mypkg"], root) is None


def test_selection_follows_imports_in_a_flat_layout(tmp_path: Path) -> None:
    root = _flat_project(tmp_path)
    (root / "mypkg/__init__.py").write_text("from .core import *\n", encoding="utf-8")
    (root / "mypkg/core.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests/test_f.py").write_text(
        "import mypkg\n\n\ndef test_f():\n    assert mypkg.f() == 1\n", encoding="utf-8"
    )
    repo = GitRepo(root)
    repo.commit("initial")
    (root / "mypkg/core.py").write_text("def f():\n    return 2\n", encoding="utf-8")
    config = Config(root=root, source_paths=("mypkg",), test_paths=("tests",))
    selection = select(config, base="HEAD", use_map=False)
    assert selection.nodeids == ["tests/test_f.py"]
