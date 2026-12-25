"""Tests whose outcome depends on another test running before them."""

import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from helpers import copy_sample_project
from impacta.order import check_order


def _run(tests: Sequence[str]) -> dict[str, str]:
    """A fake run: the last test fails when "t::polluter" ran before it."""
    return {tests[-1]: "failed" if "t::polluter" in tests[:-1] else "passed"}


def test_bisection_finds_the_test_another_depends_on() -> None:
    run = _run
    before = [f"t::t{i}" for i in range(20)]
    before.insert(13, "t::polluter")
    report = check_order("t::victim", before, run)
    assert (report.alone, report.after_others) == ("passed", "failed")
    assert report.depends_on == "t::polluter"
    assert report.runs <= 9  # 2 + about log2(21) + 1, not 21


def test_a_test_failing_alone_too_does_not_depend_on_order() -> None:
    report = check_order("t::v", ["t::a", "t::b"], lambda tests: {"t::v": "failed"})
    assert not report.order_dependent
    assert report.depends_on is None
    assert "does not depend on their order" in report.describe()


def _env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith(("IMPACTA_", "PYTEST_XDIST"))}


def test_check_order_records_the_pair_and_selection_runs_both(tmp_path: Path) -> None:
    root = copy_sample_project(tmp_path / "project")
    (root / "src/shop/settings.py").write_text("CURRENCY = 'EUR'\n", encoding="utf-8")
    (root / "tests/test_aa_settings.py").write_text(
        "from shop import settings\n\n\n"
        "def test_switch_currency():\n"
        "    settings.CURRENCY = 'USD'  # never restored\n"
        "    assert settings.CURRENCY == 'USD'\n",
        encoding="utf-8",
    )
    (root / "tests/test_zz_report.py").write_text(
        "from shop import settings\n\n\n"
        "def test_report_currency():\n"
        "    assert settings.CURRENCY == 'USD'  # true only after the other test\n",
        encoding="utf-8",
    )

    def pytest(*args: str) -> str:
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args]
        return subprocess.run(
            command, cwd=root, capture_output=True, text=True, env=_env(), check=False
        ).stdout

    assert "13 passed" in pytest("--impacta")
    found = subprocess.run(
        [
            sys.executable,
            "-m",
            "impacta",
            "check-order",
            "tests/test_zz_report.py::test_report_currency",
        ],
        cwd=root,
        capture_output=True,
        text=True,
        env=_env(),
        check=False,
    ).stdout
    found = " ".join(found.split())  # the console wraps long lines
    assert "failed alone but passed after tests/test_aa_settings.py::test_switch_currency" in found
    # A change to what the first test runs selects the second one too, which
    # alone would fail for no reason.
    test = root / "tests/test_aa_settings.py"
    test.write_text(test.read_text().replace("= 'USD'", "= 'US' + 'D'"), encoding="utf-8")
    assert "2 passed" in pytest("--impacta")


def test_a_full_run_points_at_a_failure_the_selection_could_not_see(tmp_path: Path) -> None:
    root = copy_sample_project(tmp_path / "project")
    (root / "src/shop/settings.py").write_text("CURRENCY = 'EUR'\n", encoding="utf-8")
    (root / "tests/test_aa_settings.py").write_text(
        "from shop import settings\n\n\n"
        "def test_switch_currency():\n"
        "    settings.CURRENCY = 'USD'  # never restored\n",
        encoding="utf-8",
    )
    (root / "tests/test_zz_report.py").write_text(
        "from shop import settings\n\n\n"
        "def test_report_currency():\n"
        "    assert settings.CURRENCY == 'USD'\n",
        encoding="utf-8",
    )

    def pytest(*args: str) -> str:
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args]
        return subprocess.run(
            command, cwd=root, capture_output=True, text=True, env=_env(), check=False
        ).stdout

    assert "13 passed" in pytest("--impacta")
    test = root / "tests/test_aa_settings.py"
    test.write_text(test.read_text().replace("'USD'", "'GBP'"), encoding="utf-8")
    # The selection runs the changed test only: the other one runs none of it.
    assert "1 passed" in pytest("--impacta")
    full = " ".join(pytest("--impacta-all").split())
    assert "1 failed" in full
    assert "impacta check-order tests/test_zz_report.py::test_report_currency" in full
