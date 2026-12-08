import subprocess
import sys

import pytest

from helpers import GitRepo, edit_line, sample_repo_with_map


@pytest.fixture
def repo(git_repo: GitRepo) -> GitRepo:
    return sample_repo_with_map(git_repo)


def _pytest(repo: GitRepo, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *args],
        cwd=repo.root,
        capture_output=True,
        text=True,
        check=False,
    )


def test_plugin_is_inert_without_the_flag(repo: GitRepo) -> None:
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return 0")
    result = _pytest(repo, "-q")
    assert "11 passed" in result.stdout, result.stdout


def test_runs_only_affected_tests(repo: GitRepo) -> None:
    edit_line(
        repo.root / "src/shop/discounts.py", 9, "    return max(0, cents - to_cents(amount) + 0)"
    )
    result = _pytest(repo, "--impacta")
    assert "impacta: 1 selected from 1 changed file(s) since HEAD" in result.stdout
    assert "1 passed, 10 deselected" in result.stdout, result.stdout


def test_failing_selected_test_fails_the_run(repo: GitRepo) -> None:
    edit_line(repo.root / "src/shop/money.py", 6, '    return f"{cents}"')
    result = _pytest(repo, "--impacta")
    assert result.returncode == 1
    assert "2 failed" in result.stdout, result.stdout


def test_full_suite_when_dependencies_change(repo: GitRepo) -> None:
    pyproject = repo.root / "pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace(">=3.11", ">=3.11,<4"))
    result = _pytest(repo, "--impacta")
    assert "impacta: running the full suite" in result.stdout
    assert "11 passed" in result.stdout


def test_base_option(repo: GitRepo) -> None:
    base = repo.git("rev-parse", "HEAD")
    edit_line(
        repo.root / "src/shop/utils/strings.py", 5, '    return text.lower().replace(" ", "-")'
    )
    repo.commit("simpler slugify")
    result = _pytest(repo, "--impacta", f"--impacta-base={base}")
    assert "deselected" in result.stdout
    assert "passed" in result.stdout or "failed" in result.stdout
