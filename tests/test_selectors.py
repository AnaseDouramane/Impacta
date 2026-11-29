from pathlib import Path

import pytest

from helpers import copy_sample_project
from impacta.config import load_config
from impacta.coverage import run_with_coverage
from impacta.discovery import discover_modules
from impacta.git import ChangedFile, FileLineChanges
from impacta.graph import DependencyGraph
from impacta.imports import parse_file
from impacta.selectors import (
    CoverageSelector,
    SelectionContext,
    Selector,
    SelectorResult,
    StaticSelector,
)
from impacta.store import CoverageMap, read_coverage_data


@pytest.fixture(scope="module")
def project_and_store(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, CoverageMap]:
    project = copy_sample_project(tmp_path_factory.mktemp("sel") / "sample_project")
    run = run_with_coverage(load_config(project))
    store = CoverageMap(project / ".impacta" / "map.sqlite")
    store.replace_all(read_coverage_data(run.data_file, project), project, run.results)
    return project, store


def _context(
    project: Path,
    changes: list[ChangedFile],
    lines: list[FileLineChanges] | None = None,
    store: CoverageMap | None = None,
) -> SelectionContext:
    config = load_config(project)
    graph = DependencyGraph.build(project, discover_modules(project, config.source_paths))
    return SelectionContext(
        config=config,
        changes=changes,
        graph=graph,
        parse=parse_file,
        line_changes=lines or [],
        store=store,
    )


def test_selectors_follow_the_protocol() -> None:
    selectors: list[Selector] = [StaticSelector(), CoverageSelector()]
    assert [selector.name for selector in selectors] == ["static", "coverage"]


def test_static_selector_works_at_file_level(project_and_store: tuple[Path, CoverageMap]) -> None:
    project, _ = project_and_store
    result = StaticSelector().select(
        _context(project, [ChangedFile("src/shop/discounts.py", "modified")])
    )
    assert sorted(result.tests) == [
        "tests/test_cart.py",
        "tests/test_checkout.py",
        "tests/test_discounts.py",
    ]


def test_coverage_selector_works_at_test_level(
    project_and_store: tuple[Path, CoverageMap],
) -> None:
    project, store = project_and_store
    change = FileLineChanges("src/shop/discounts.py", "src/shop/discounts.py", {9}, {9})
    result = CoverageSelector().select(
        _context(project, [ChangedFile("src/shop/discounts.py", "modified")], [change], store)
    )
    assert list(result.tests) == ["tests/test_discounts.py::test_apply_fixed_never_negative"]
    assert result.fallback_files == {}


def test_coverage_selector_without_map_falls_back(
    project_and_store: tuple[Path, CoverageMap],
) -> None:
    project, _ = project_and_store
    result = CoverageSelector().select(
        _context(project, [ChangedFile("src/shop/money.py", "modified")])
    )
    assert result.fallback_files == {"src/shop/money.py": "no coverage map"}


def test_result_deduplicates_reasons() -> None:
    result = SelectorResult()
    result.add("tests/test_a.py", "depends on a")
    result.add("tests/test_a.py", "depends on a")
    assert result.tests == {"tests/test_a.py": ["depends on a"]}
