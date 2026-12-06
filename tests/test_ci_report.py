from pathlib import Path

import pytest
from typer.testing import CliRunner

from helpers import GitRepo, edit_line, sample_repo_with_map
from impacta.ci import run_ci
from impacta.ci_report import COMMENT_MARKER, estimate_savings, render_comment
from impacta.cli import app
from impacta.config import load_config


def test_comment_for_a_selected_run(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return 1")
    config = load_config(repo.root)
    result = run_ci(config, "HEAD", mode="selected", env={})
    comment = render_comment(config, result)
    assert comment.startswith(COMMENT_MARKER)
    assert "Ran **1 test(s)** affected by 1 changed file(s) since `HEAD`: **1 failed**." in comment
    assert "| Tests run | 1 of 11 (9%) |" in comment
    assert (
        "- `tests/test_discounts.py::test_apply_fixed_never_negative`: runs src/shop/discounts.py:9"
        in comment
    )
    savings = estimate_savings(config, result)
    assert savings is not None and savings.total_tests == 11


def test_comment_for_a_full_run_and_untraced_files(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    repo.write("requirements.txt", "requests\n")
    repo.write("src/shop/data/currencies.yaml", "EUR: 1\n")
    config = load_config(repo.root)
    comment = render_comment(config, run_ci(config, "HEAD", mode="selected", env={}))
    assert "Ran the **full suite** (requirements.txt changed and can affect every test)" in comment
    assert "Not traced, no test selected for them: `src/shop/data/currencies.yaml`" in comment


def test_comment_when_nothing_ran(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    config = load_config(repo.root)
    comment = render_comment(config, run_ci(config, "HEAD", mode="selected", env={}))
    assert "No tests affected by the changes since `HEAD`." in comment


def test_ci_run_writes_the_comment_file(git_repo: GitRepo, tmp_path: Path) -> None:
    repo = sample_repo_with_map(git_repo)
    edit_line(
        repo.root / "src/shop/discounts.py", 9, "    return max(0, cents - to_cents(amount) + 0)"
    )
    body = tmp_path / "comment.md"
    result = CliRunner().invoke(
        app,
        [
            "ci",
            "run",
            "--project",
            str(repo.root),
            "--mode",
            "selected",
            "--base",
            "HEAD",
            "--comment-file",
            str(body),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "all passed" in body.read_text()


def test_job_summary_includes_failures(
    git_repo: GitRepo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = sample_repo_with_map(git_repo)
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return 1")
    summary = tmp_path / "summary.md"
    summary.write_text("# Earlier step\n")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    result = CliRunner().invoke(
        app, ["ci", "run", "--project", str(repo.root), "--mode", "selected", "--base", "HEAD"]
    )
    assert result.exit_code == 1
    text = summary.read_text()
    assert text.startswith("# Earlier step\n### Impacta")
    assert COMMENT_MARKER not in text
    assert "#### Failures" in text
    assert "assert apply_fixed(500, 10) == 0" in text
