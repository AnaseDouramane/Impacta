import shutil
import sys
from collections import defaultdict
from pathlib import Path

import pytest
from coverage.numbits import numbits_to_nums

from impacta.config import load_config
from impacta.coverage import (
    read_results,
    recorded_lines,
    run_with_coverage,
    runs_whole_suite,
)
from impacta.results import CoverageRunError


def _contexts_by_line(data_file: Path, source_file: Path) -> dict[int, list[str]]:
    found: dict[int, list[str]] = defaultdict(list)
    for context, measured, lines in recorded_lines(data_file):
        if Path(measured) == source_file:
            for line in numbits_to_nums(lines):
                found[line].append(context)
    return dict(found)


def test_records_a_context_per_test(sample_project: Path) -> None:
    run = run_with_coverage(load_config(sample_project))
    assert run.returncode == 0
    lines = _contexts_by_line(run.data_file, sample_project / "src/shop/money.py")
    # Body of to_cents runs inside tests that build products or call it directly.
    body = lines[2]
    assert "tests/test_money.py::test_to_cents_rounds" in body
    assert "tests/test_catalog.py::test_make_product_converts_price" in body
    assert "tests/test_strings.py::test_slugify" not in body


def test_import_time_lines_use_a_context_naming_the_module(sample_project: Path) -> None:
    run = run_with_coverage(load_config(sample_project))
    lines = _contexts_by_line(run.data_file, sample_project / "src/shop/money.py")
    assert lines[1] == ["@import:src/shop/money.py"]  # the def line runs on import


def test_runs_only_the_requested_tests(sample_project: Path) -> None:
    run = run_with_coverage(load_config(sample_project), ["tests/test_strings.py"])
    contexts = {context for context, _, _ in recorded_lines(run.data_file)}
    tests = {c for c in contexts if c and not c.startswith("@import:")}
    assert tests == {"tests/test_strings.py::test_slugify"}


def test_failing_tests_still_produce_data(sample_project: Path) -> None:
    test_file = sample_project / "tests/test_money.py"
    test_file.write_text(test_file.read_text().replace("== 2000", "== 1"))
    run = run_with_coverage(load_config(sample_project), ["tests/test_money.py"])
    assert run.returncode == 1
    lines = _contexts_by_line(run.data_file, sample_project / "src/shop/money.py")
    assert "tests/test_money.py::test_to_cents_rounds" in lines[2]


def test_broken_invocation_raises(sample_project: Path) -> None:
    with pytest.raises(CoverageRunError):
        run_with_coverage(load_config(sample_project), pytest_args=["--no-such-option"])


def test_a_run_that_dies_half_way_is_an_error(sample_project: Path) -> None:
    # pytest-timeout ends the process with exit code 1, the code of a failed test.
    (sample_project / "tests/test_dies.py").write_text(
        "import os\n\n\ndef test_dies() -> None:\n    os._exit(1)\n"
    )
    with pytest.raises(CoverageRunError, match="stopped before the end"):
        run_with_coverage(load_config(sample_project))


def test_records_outcome_and_duration_per_test(sample_project: Path) -> None:
    test_file = sample_project / "tests/test_money.py"
    test_file.write_text(test_file.read_text().replace("== 2000", "== 1"))
    run = run_with_coverage(load_config(sample_project))
    assert len(run.results) == 11
    assert run.results["tests/test_money.py::test_to_cents_rounds"].outcome == "failed"
    assert run.results["tests/test_money.py::test_format_price"].outcome == "passed"
    assert all(result.duration >= 0 for result in run.results.values())


def test_skipped_tests_are_reported(sample_project: Path) -> None:
    (sample_project / "tests/test_skip.py").write_text(
        "import pytest\n\n\n"
        "@pytest.mark.skip(reason='later')\n"
        "def test_later() -> None:\n"
        "    pass\n"
    )
    run = run_with_coverage(load_config(sample_project), ["tests/test_skip.py"])
    assert run.results["tests/test_skip.py::test_later"].outcome == "skipped"


def test_read_results_tolerates_missing_file(tmp_path: Path) -> None:
    assert read_results(tmp_path / "missing.json") == {}


def test_works_with_pytest_xdist(sample_project: Path) -> None:
    run = run_with_coverage(load_config(sample_project), pytest_args=["-n", "2"])
    assert run.returncode == 0
    assert len(run.results) == 11
    lines = _contexts_by_line(run.data_file, sample_project / "src/shop/money.py")
    assert "tests/test_money.py::test_to_cents_rounds" in lines[2]
    assert "tests/test_catalog.py::test_make_product_converts_price" in lines[2]
    assert not list(run.data_file.parent.glob(".coverage.*"))


def _slow_test(project: Path) -> None:
    (project / "tests/test_slow.py").write_text(
        "import time\n\n\ndef test_slow() -> None:\n    time.sleep(30)\n"
    )


def test_timeout_stops_the_run(sample_project: Path) -> None:
    import time

    _slow_test(sample_project)
    started = time.monotonic()
    with pytest.raises(CoverageRunError, match="timed out after 1s"):
        run_with_coverage(load_config(sample_project), ["tests/test_slow.py"], timeout=1)
    assert time.monotonic() - started < 10


def test_cancel_stops_the_run(sample_project: Path) -> None:
    import threading
    import time

    _slow_test(sample_project)
    cancel = threading.Event()
    threading.Timer(0.5, cancel.set).start()
    started = time.monotonic()
    with pytest.raises(CoverageRunError, match="cancelled"):
        run_with_coverage(load_config(sample_project), ["tests/test_slow.py"], cancel=cancel)
    assert time.monotonic() - started < 10


def test_node_ids_are_relative_to_the_project(sample_project: Path, tmp_path: Path) -> None:
    # A project without its own pytest configuration, inside a directory that has one:
    # pytest would take the outer directory as rootdir and prefix every node id.
    outer = tmp_path / "outer"
    project = outer / "project"
    shutil.copytree(sample_project, project)
    (outer / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    pyproject = project / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8")
    pyproject.write_text(text.split("[tool.pytest.ini_options]")[0], encoding="utf-8")
    (project / "conftest.py").write_text(
        "import pathlib, sys\n\nsys.path.insert(0, str(pathlib.Path(__file__).parent / 'src'))\n",
        encoding="utf-8",
    )
    run = run_with_coverage(load_config(project))
    assert len(run.results) == 11
    assert all(nodeid.startswith("tests/") for nodeid in run.results)


@pytest.mark.parametrize(
    ("args", "whole"),
    [
        ([], True),
        (["-W", "error", "-n", "4", "--ignore=tests/slow.py", "-q"], True),
        (["-o", "addopts="], True),
        (["tests/test_cart.py"], False),
        (["-k", "cart"], False),
        (["-kcart"], False),
        (["-m", "not slow"], False),
        (["-x"], False),
        (["--maxfail=2"], False),
        (["--unknown-option", "value"], False),
    ],
)
def test_runs_whole_suite(args: list[str], whole: bool) -> None:
    assert runs_whole_suite(args) is whole


@pytest.mark.skipif(
    sys.platform == "win32", reason="on Windows the folders of finished runs are left in place"
)
def test_each_run_works_in_a_folder_of_its_own(tmp_path: Path) -> None:
    import os
    import subprocess
    import sys

    from impacta.coverage import session_dir

    base = tmp_path / "work"
    # A run still going in another process keeps its folder.
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        (base / f"{other.pid}-1").mkdir(parents=True)
        (base / f"{other.pid}-1" / "selection.json").write_text("[]")
        # A run that ended loses it.
        finished = subprocess.run(
            [sys.executable, "-c", "import os; print(os.getpid())"],
            capture_output=True,
            text=True,
            check=True,
        )
        (base / f"{finished.stdout.strip()}-1").mkdir()
        mine = session_dir(base)
        assert mine.parent == base and mine.name.startswith(f"{os.getpid()}-")
        assert (base / f"{other.pid}-1" / "selection.json").exists()
        assert not (base / f"{finished.stdout.strip()}-1").exists()
    finally:
        other.kill()
        other.wait()
