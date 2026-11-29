from pathlib import Path

import coverage
import pytest

from impacta.config import load_config
from impacta.coverage import CoverageRunError, run_with_coverage


def _contexts_by_line(data_file: Path, source_file: Path) -> dict[int, list[str]]:
    data = coverage.CoverageData(basename=str(data_file))
    data.read()
    return data.contexts_by_lineno(str(source_file))


def test_records_a_context_per_test(sample_project: Path) -> None:
    run = run_with_coverage(load_config(sample_project))
    assert run.returncode == 0
    lines = _contexts_by_line(run.data_file, sample_project / "src/shop/money.py")
    # Body of to_cents runs inside tests that build products or call it directly.
    body = lines[2]
    assert "tests/test_money.py::test_to_cents_rounds" in body
    assert "tests/test_catalog.py::test_make_product_converts_price" in body
    assert "tests/test_strings.py::test_slugify" not in body


def test_import_time_lines_use_the_empty_context(sample_project: Path) -> None:
    run = run_with_coverage(load_config(sample_project))
    lines = _contexts_by_line(run.data_file, sample_project / "src/shop/money.py")
    assert "" in lines[1]  # the def line runs when the module is imported


def test_runs_only_the_requested_tests(sample_project: Path) -> None:
    run = run_with_coverage(load_config(sample_project), ["tests/test_strings.py"])
    data = coverage.CoverageData(basename=str(run.data_file))
    data.read()
    assert data.measured_contexts() == {"", "tests/test_strings.py::test_slugify"}


def test_failing_tests_still_produce_data(sample_project: Path) -> None:
    test_file = sample_project / "tests/test_money.py"
    test_file.write_text(test_file.read_text().replace("== 2000", "== 1"))
    run = run_with_coverage(load_config(sample_project), ["tests/test_money.py"])
    assert run.returncode == 1
    assert run.data_file.exists()


def test_broken_invocation_raises(sample_project: Path) -> None:
    with pytest.raises(CoverageRunError):
        run_with_coverage(load_config(sample_project), pytest_args=["--no-such-option"])
