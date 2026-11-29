import pytest

from helpers import copy_sample_project
from impacta.config import load_config
from impacta.coverage import run_with_coverage
from impacta.coverage_select import select_by_coverage
from impacta.git import FileLineChanges
from impacta.store import CoverageMap, read_coverage_data


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> CoverageMap:
    project = copy_sample_project(tmp_path_factory.mktemp("cov") / "sample_project")
    run = run_with_coverage(load_config(project))
    coverage_map = CoverageMap(project / ".impacta" / "map.sqlite")
    coverage_map.replace_all(read_coverage_data(run.data_file, project), project)
    return coverage_map


def _change(path: str, lines: set[int]) -> FileLineChanges:
    return FileLineChanges(old_path=path, new_path=path, old_lines=lines, new_lines=lines)


def test_tests_covering_lines(store: CoverageMap) -> None:
    hits = store.tests_covering("src/shop/money.py", {6})
    assert set(hits) == {
        "tests/test_money.py::test_format_price",
        "tests/test_checkout.py::test_receipt",
    }
    assert hits["tests/test_money.py::test_format_price"] == {6}


def test_change_in_function_body_selects_only_tests_that_run_it(store: CoverageMap) -> None:
    selection = select_by_coverage(store, [_change("src/shop/discounts.py", {9})])
    assert set(selection.tests) == {"tests/test_discounts.py::test_apply_fixed_never_negative"}
    assert selection.tests["tests/test_discounts.py::test_apply_fixed_never_negative"] == [
        "runs src/shop/discounts.py:9"
    ]


def test_line_level_is_finer_than_file_level(store: CoverageMap) -> None:
    # apply_percentage (line 5) runs in cart and checkout tests, apply_fixed (line 9) does not.
    percentage = select_by_coverage(store, [_change("src/shop/discounts.py", {5})])
    assert "tests/test_cart.py::test_total_with_discount" in percentage.tests
    fixed = select_by_coverage(store, [_change("src/shop/discounts.py", {9})])
    assert "tests/test_cart.py::test_total_with_discount" not in fixed.tests


def test_lines_no_test_runs_select_nothing(store: CoverageMap) -> None:
    assert select_by_coverage(store, [_change("src/shop/money.py", {3})]).tests == {}


def test_import_time_lines(store: CoverageMap) -> None:
    assert {1, 5} <= store.import_time_lines("src/shop/money.py")
    assert store.import_time_lines("src/unknown.py") == set()
    assert store.has_file("src/shop/money.py")
    assert not store.has_file("src/unknown.py")


def test_new_file_falls_back(store: CoverageMap) -> None:
    change = FileLineChanges(old_path=None, new_path="src/shop/new.py", new_lines={1})
    selection = select_by_coverage(store, [change])
    assert selection.fallback == {"src/shop/new.py": "new file"}
    assert selection.tests == {}


def test_deleted_file_falls_back(store: CoverageMap) -> None:
    change = FileLineChanges(old_path="src/shop/money.py", new_path=None, old_lines={1, 2})
    assert select_by_coverage(store, [change]).fallback == {"src/shop/money.py": "file deleted"}


def test_file_missing_from_map_falls_back(store: CoverageMap) -> None:
    selection = select_by_coverage(store, [_change("src/shop/data/tax_rates.json", {2})])
    assert selection.fallback == {"src/shop/data/tax_rates.json": "not in the coverage map"}


def test_import_time_change_falls_back_and_keeps_line_hits(store: CoverageMap) -> None:
    # Line 5 is "def format_price" (runs at import), line 6 is its body.
    selection = select_by_coverage(store, [_change("src/shop/money.py", {5, 6})])
    assert "import time" in selection.fallback["src/shop/money.py"]
    assert "tests/test_money.py::test_format_price" in selection.tests


def test_body_only_change_needs_no_fallback(store: CoverageMap) -> None:
    assert select_by_coverage(store, [_change("src/shop/money.py", {6})]).fallback == {}
