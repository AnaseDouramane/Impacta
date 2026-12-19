from pathlib import Path

import pytest

from helpers import copy_sample_project
from impacta.config import load_config
from impacta.coverage import read_coverage_data, run_with_coverage
from impacta.coverage_select import select_by_coverage
from impacta.git import FileLineChanges
from impacta.languages.python import function_spans
from impacta.store import CoverageMap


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


SPAN_SOURCE = """\
import functools


@functools.cache
def area(
    width: int,
    height: int = 1,
) -> int:
    "Docstring."
    return width * height


def one_liner(): return 1


class Box:
    def volume(self, depth: int) -> int:
        return depth
"""


def test_function_spans() -> None:
    spans = {span.name: span for span in function_spans(SPAN_SOURCE)}
    assert spans["area"].signature == frozenset({5, 6, 7, 8})
    assert spans["area"].body == frozenset({9, 10})
    assert spans["volume"].signature == frozenset({17})
    assert "one_liner" not in spans
    assert function_spans("def broken(:\\n") == []


def test_signature_change_selects_tests_that_run_the_body(store: CoverageMap) -> None:
    source = (Path(__file__).parent / "fixtures/sample_project/src/shop/discounts.py").read_text()
    # Line 8 is "def apply_fixed(...)": runs at import, but only matters through calls.
    selection = select_by_coverage(
        store,
        [_change("src/shop/discounts.py", {8})],
        read_source=lambda _: source,
        spans=function_spans,
    )
    assert selection.fallback == {}
    assert selection.tests == {
        "tests/test_discounts.py::test_apply_fixed_never_negative": [
            "calls apply_fixed(), whose signature changed (line 8)"
        ]
    }


def test_module_level_change_still_falls_back(store: CoverageMap) -> None:
    source = (Path(__file__).parent / "fixtures/sample_project/src/shop/discounts.py").read_text()
    # Line 1 is an import: every importer can be affected.
    selection = select_by_coverage(
        store,
        [_change("src/shop/discounts.py", {1, 8})],
        read_source=lambda _: source,
        spans=function_spans,
    )
    assert selection.fallback == {
        "src/shop/discounts.py": "changes code that runs at import time (line 1)"
    }


def test_file_imported_before_measuring_began(tmp_path: Path) -> None:
    # A module the test runner or a plugin loads first has no recorded import:
    # its signatures and module-level lines still run at import.
    project = copy_sample_project(tmp_path / "sample_project")
    run = run_with_coverage(load_config(project))
    coverage_map = CoverageMap(project / ".impacta" / "map.sqlite")
    coverage_map.replace_all(read_coverage_data(run.data_file, project), project)
    coverage_map.connection.execute(
        "DELETE FROM import_time WHERE file_id = (SELECT id FROM file WHERE path = ?)",
        ("src/shop/discounts.py",),
    )
    assert coverage_map.import_time_lines("src/shop/discounts.py") == set()
    source = (project / "src/shop/discounts.py").read_text()

    def select(lines: set[int]):  # type: ignore[no-untyped-def]
        return select_by_coverage(
            coverage_map,
            [_change("src/shop/discounts.py", lines)],
            read_source=lambda _: source,
            spans=function_spans,
        )

    signature = select({8})
    assert signature.fallback == {}
    assert signature.tests == {
        "tests/test_discounts.py::test_apply_fixed_never_negative": [
            "calls apply_fixed(), whose signature changed (line 8)"
        ]
    }
    assert select({1}).fallback == {
        "src/shop/discounts.py": "changes code that runs at import time (line 1)"
    }
    assert select({9}).fallback == {}


def test_a_signature_change_that_runs_nothing_new_when_defined() -> None:
    # pytest's join(abs=False) -> join(abs=True): tests that only imported the
    # module in a child process (test_meta) cannot see it; its callers can.
    from impacta.languages.python import inert_signature_lines

    old = "import os\n\n\ndef join(*args, abs=False):\n    return os.path.join(*args)\n"
    assert inert_signature_lines(old, old.replace("abs=False", "abs=True"), {4}) == {4}
    assert inert_signature_lines(old, old.replace("abs=False", "abs=(1, -2)"), {4}) == {4}
    # A default that is computed, a new decorator, an annotation: definition can differ.
    assert inert_signature_lines(old, old.replace("abs=False", "abs=os.sep"), {4}) == set()
    decorated = old.replace("def join", "@cache\ndef join")
    assert inert_signature_lines(old, decorated, {4}) == set()
    annotated = old.replace("abs=False", "abs: Flag = False")
    assert inert_signature_lines(old, annotated, {4}) == set()
    postponed = "from __future__ import annotations\n" + old
    assert inert_signature_lines(
        postponed, postponed.replace("abs=False", "abs: Flag = True"), {5}
    ) == {5}
    # Methods are matched by class.
    method = (
        "class A:\n    def f(self, x=1):\n        return x\n\n\n"
        "class B:\n    def f(self, x=1):\n        return x\n"
    )
    assert inert_signature_lines(
        method,
        method.replace(
            "x=1):\n        return x\n\n\nclass B", "x=2):\n        return x\n\n\nclass B"
        ),
        {2},
    ) == {2}
