from pathlib import Path

import yaml
from typer.testing import CliRunner

from helpers import GitRepo, edit_line, sample_repo_with_map
from impacta.ci import run_ci
from impacta.cli import app
from impacta.config import load_config

ACTION = Path(__file__).parents[1] / "action.yml"


def test_action_metadata_is_valid() -> None:
    action = yaml.safe_load(ACTION.read_text())
    assert action["runs"]["using"] == "composite"
    assert {"base", "pytest-args", "working-directory"} <= set(action["inputs"])
    commands = " ".join(step.get("run", "") for step in action["runs"]["steps"])
    assert "impacta ci run" in commands


def test_run_ci_runs_selected_tests(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return 1")
    result = run_ci(load_config(repo.root), "HEAD", env={})
    assert result.mode == "selected"
    assert result.report is not None
    assert result.report.failed == 1
    assert result.exit_code == 1


def test_run_ci_with_nothing_to_do(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    result = run_ci(load_config(repo.root), "HEAD", env={})
    assert result.report is None
    assert result.exit_code == 0
    assert result.notes == ["no tests affected since HEAD"]


def test_ci_run_command(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    edit_line(
        repo.root / "src/shop/discounts.py", 9, "    return max(0, cents - to_cents(amount) + 0)"
    )
    result = CliRunner().invoke(app, ["ci", "run", "--project", str(repo.root)])
    assert result.exit_code == 0, result.output
    assert "1 passed" in result.output
