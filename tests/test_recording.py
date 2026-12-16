from pathlib import Path

import pytest

from helpers import copy_sample_project
from impacta.config import load_config
from impacta.coverage import read_coverage_data, run_with_coverage
from impacta.engine import select
from impacta.recording import (
    FAILED,
    covers,
    finish_run,
    start_build,
    start_run,
    still_owed,
)
from impacta.results import Collection, TestResult
from impacta.store import CoverageMap

PASSED = TestResult("passed", 0.1)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "tests").mkdir()
    for name in ("test_a.py", "test_b.py"):
        (tmp_path / "tests" / name).write_text("", encoding="utf-8")
    return tmp_path


def test_covers_files_classes_tests_and_parameters() -> None:
    assert covers("tests/test_a.py", "tests/test_a.py::test_x")
    assert covers("tests/test_a.py::TestK", "tests/test_a.py::TestK::test_x")
    assert covers("tests/test_a.py::test_x", "tests/test_a.py::test_x[1]")
    assert not covers("tests/test_a.py::test_x", "tests/test_a.py::test_xy")
    assert not covers("tests/test_a.py", "tests/test_ab.py::test_x")


def test_a_test_that_ran_is_settled(root: Path) -> None:
    collection = Collection(
        items=frozenset({"tests/test_a.py::test_x", "tests/test_a.py::test_y"}),
        files={"tests/test_a.py": "passed"},
    )
    owed = {"tests/test_a.py::test_x": "why", "tests/test_a.py": "why"}
    left = still_owed(owed, {"tests/test_a.py::test_x": PASSED}, collection, root)
    # test_y was collected and deselected (-k): the file is still owed.
    assert left == {"tests/test_a.py": "why"}


def test_a_file_not_collected_stays_owed(root: Path) -> None:
    collection = Collection(items=frozenset(), files={"tests/test_b.py": "passed"})
    assert still_owed({"tests/test_a.py::t": "why"}, {}, collection, root) == {
        "tests/test_a.py::t": "why"
    }


def test_a_file_that_failed_to_collect_stays_owed(root: Path) -> None:
    collection = Collection(files={"tests/test_a.py": "failed"})
    assert still_owed({"tests/test_a.py": "why"}, {}, collection, root) == {
        "tests/test_a.py": "why"
    }


def test_a_deleted_test_is_settled(root: Path) -> None:
    collection = Collection(items=frozenset(), files={"tests/test_a.py": "passed"})
    assert still_owed({"tests/test_a.py::gone": "why"}, {}, collection, root) == {}


def test_a_deleted_file_is_settled(root: Path) -> None:
    assert still_owed({"tests/test_gone.py::t": "why"}, {}, None, root) == {}


def test_partly_collected_files_settle_only_what_was_asked_for(root: Path) -> None:
    # pytest asked for one test by id collects only it, and reports no module.
    collection = Collection(
        items=frozenset({"tests/test_a.py::test_x"}),
        files={"tests/test_a.py": "partial"},
        args=("tests/test_a.py::test_x",),
    )
    results = {"tests/test_a.py::test_x": PASSED}
    owed = {"tests/test_a.py::test_x": "why", "tests/test_a.py::test_y": "why"}
    assert still_owed(owed, results, collection, root) == {"tests/test_a.py::test_y": "why"}


def test_without_a_collection_one_run_test_settles_its_id(root: Path) -> None:
    owed = {"tests/test_a.py": "why", "tests/test_b.py": "why"}
    assert still_owed(owed, {"tests/test_a.py::t": PASSED}, None, root) == {
        "tests/test_b.py": "why"
    }


def _run(project: Path, tests: list[str]) -> tuple[dict[str, TestResult], object, object]:
    run = run_with_coverage(load_config(project), tests)
    return run.results, read_coverage_data(run.data_file, project, run.results), run.collection


def test_build_then_advance_owes_what_did_not_run(tmp_path: Path) -> None:
    project = copy_sample_project(tmp_path / "p")
    config = load_config(project)
    start = start_build(config)
    results, snapshot, collection = _run(project, [])
    built = finish_run(
        config,
        start,
        results,
        snapshot,
        collection=collection,
        whole_suite=True,  # type: ignore[arg-type]
    )
    assert built.action == "built"
    money = project / "src/shop/money.py"
    money.write_text(
        money.read_text(encoding="utf-8").replace('f"€{cents', 'f"EUR {cents'), encoding="utf-8"
    )
    selection = select(config)
    assert sorted(selection.nodeids) == [
        "tests/test_checkout.py::test_receipt",
        "tests/test_money.py::test_format_price",
    ]
    start = start_run(config, selection)
    results, snapshot, collection = _run(project, ["tests/test_money.py::test_format_price"])
    updated = finish_run(
        config,
        start,
        results,
        snapshot,
        collection=collection,
        whole_suite=False,  # type: ignore[arg-type]
    )
    assert updated.action == "updated"
    with CoverageMap.open(config) as store:
        assert store.pending() == {
            "tests/test_checkout.py::test_receipt": "runs src/shop/money.py:6",
            "tests/test_money.py::test_format_price": FAILED,
        }
    # The map moved past the change, and still selects both.
    assert sorted(select(config).nodeids) == [
        "tests/test_checkout.py::test_receipt",
        "tests/test_money.py::test_format_price",
    ]


def test_a_file_edited_during_the_run_keeps_the_map(tmp_path: Path) -> None:
    project = copy_sample_project(tmp_path / "p")
    config = load_config(project)
    start = start_build(config)
    results, snapshot, collection = _run(project, [])
    finish_run(config, start, results, snapshot, collection=collection, whole_suite=True)  # type: ignore[arg-type]
    money = project / "src/shop/money.py"
    money.write_text(money.read_text(encoding="utf-8") + "\n# one\n", encoding="utf-8")
    selection = select(config)
    start = start_run(config, selection)
    results, snapshot, collection = _run(project, selection.nodeids or ["tests/test_money.py"])
    # Saved while the tests ran.
    money.write_text(money.read_text(encoding="utf-8") + "# two\n", encoding="utf-8")
    kept = finish_run(
        config,
        start,
        results,
        snapshot,
        collection=collection,
        whole_suite=False,  # type: ignore[arg-type]
    )
    assert kept.action == "kept"
    assert "src/shop/money.py" in kept.detail
