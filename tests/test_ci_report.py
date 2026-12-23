from pathlib import Path

import pytest
from typer.testing import CliRunner

from helpers import GitRepo, edit_line, sample_repo_with_map
from impacta.ci import CIResult, run_ci
from impacta.ci_report import COMMENT_MARKER, estimate_savings, render_comment, render_summary
from impacta.cli import app
from impacta.config import Config, load_config
from impacta.engine import EngineSelection
from impacta.runs import RunReport
from impacta.select import SelectedTest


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


def test_a_run_that_stopped_is_not_a_pass(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    (repo.root / "tests/test_money.py").write_text("import no_such_module\n", encoding="utf-8")
    config = load_config(repo.root)
    result = run_ci(config, "HEAD", mode="selected", env={})
    assert result.exit_code == 2
    comment = render_comment(config, result)
    assert "all passed" not in comment and "Time saved" not in comment
    assert "**the run did not complete (exit code 2)**" in comment


def test_text_of_a_pull_request_stays_text(tmp_path: Path) -> None:
    # File names and messages come from the change, the comment from the workflow.
    odd = "tests/`x` <img src=y> @someone.py"
    selection = EngineSelection(
        base="main",
        tests=[SelectedTest(odd, (f"runs {odd}:3", "see [here](https://evil.example)"))],
        non_code_changes={"a`b.yaml": "data"},
    )
    report = RunReport(
        1, False, failed=1, failures=[{"nodeid": odd, "message": "```\n@someone\n```"}]
    )
    result = CIResult("selected", "main", selection, report, ["stopped:\n```\n@someone\n"])
    comment = render_comment(Config(root=tmp_path), result)
    assert f"- `` {odd} ``: runs tests/\\`x\\` &lt;img src=y> &#64;someone.py:3" in comment
    assert "](https://" not in comment
    assert "`` a`b.yaml ``" in comment
    assert "_stopped:_\n\n````\n```\n@someone" in comment
    assert "````\n```\n@someone\n```\n````" in render_summary(Config(root=tmp_path), result)
