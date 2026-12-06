import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from helpers import GitRepo, edit_line, sample_repo_with_map
from impacta.cli import app
from impacta.config import load_config
from impacta.coverage import TestResult
from impacta.savings import record_savings, summarize_savings
from impacta.store import CoverageMap, CoverageSnapshot


def test_summary(tmp_path: Path) -> None:
    with CoverageMap(tmp_path / "map.sqlite") as store:
        results = {f"t.py::t{n}": TestResult("passed", 1.0) for n in range(10)}
        store.replace_all(CoverageSnapshot({}, {}), tmp_path, results)
        record_savings(store, full_suite=False, ran_tests=2, ran_seconds=2.0)
        record_savings(store, full_suite=False, ran_tests=4, ran_seconds=4.0)
        record_savings(store, full_suite=True, ran_tests=10, ran_seconds=10.0)
        summary = summarize_savings(store)
    assert (summary.runs, summary.selected_runs) == (3, 2)
    assert summary.tests_run == 16
    assert summary.tests_skipped == 14
    assert summary.seconds_saved == 14.0
    assert summary.median_share == pytest.approx(0.3)
    assert round(summary.share_saved, 3) == round(14 / 30, 3)


def test_runs_are_recorded_and_reported(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    edit_line(
        repo.root / "src/shop/discounts.py", 9, "    return max(0, cents - to_cents(amount) + 0)"
    )
    runner = CliRunner()
    assert runner.invoke(app, ["run", "--project", str(repo.root)]).exit_code == 0
    data = json.loads(runner.invoke(app, ["stats", "--project", str(repo.root), "--json"]).output)
    assert data["selected_runs"] == 1
    assert data["tests_run"] == 1
    assert data["tests_skipped"] == 10
    human = runner.invoke(app, ["stats", "--project", str(repo.root)]).output
    assert "1 run(s), 1 with selection: 1 tests run, 10 skipped." in human
    with CoverageMap.open(load_config(repo.root)) as store:
        assert summarize_savings(store).runs == 1


def test_stats_without_runs(sample_project: Path) -> None:
    result = CliRunner().invoke(app, ["stats", "--project", str(sample_project)])
    assert "No runs recorded yet" in result.output
