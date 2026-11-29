from pathlib import PurePosixPath

import pytest

from helpers import GitRepo, edit_line, sample_repo_with_map
from impacta.config import load_config
from impacta.engine import select
from impacta.git import ChangedFile
from impacta.rules import conftest_scopes, full_suite_reasons, is_in_scope


@pytest.mark.parametrize(
    "path",
    [
        "pyproject.toml",
        "uv.lock",
        "requirements-dev.txt",
        "sub/setup.cfg",
        "pytest.ini",
        ".python-version",
    ],
)
def test_full_suite_triggers(path: str) -> None:
    assert full_suite_reasons([ChangedFile(path, "modified")]) == [
        f"{path} changed and can affect every test"
    ]


@pytest.mark.parametrize("path", ["README.md", "src/app/setup_tools.py", "docs/conf.py"])
def test_ordinary_files_do_not_trigger(path: str) -> None:
    assert full_suite_reasons([ChangedFile(path, "modified")]) == []


def test_renamed_away_trigger_counts() -> None:
    change = ChangedFile("old-requirements.md", "renamed", old_path="requirements.txt")
    assert full_suite_reasons([change])


def test_conftest_scopes() -> None:
    scopes = conftest_scopes(
        [ChangedFile("tests/unit/conftest.py", "modified"), ChangedFile("conftest.py", "added")]
    )
    assert scopes == {
        PurePosixPath("tests/unit"): "tests/unit/conftest.py",
        PurePosixPath("."): "conftest.py",
    }
    assert is_in_scope("tests/unit/test_a.py", PurePosixPath("tests/unit"))
    assert not is_in_scope("tests/other/test_b.py", PurePosixPath("tests/unit"))
    assert is_in_scope("anything/test_c.py", PurePosixPath("."))


def test_dependency_change_requires_full_suite(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    pyproject = repo.root / "pyproject.toml"
    pyproject.write_text(pyproject.read_text() + "\n[tool.other]\nflag = true\n")
    selection = select(load_config(repo.root))
    assert selection.needs_full_suite
    assert selection.full_suite_reasons == ["pyproject.toml changed and can affect every test"]


def test_conftest_change_selects_its_directory(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    repo.write("tests/conftest.py", "import pytest\n")
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return 0")
    selection = select(load_config(repo.root))
    assert not selection.needs_full_suite
    assert len(selection.tests) == 6
    discounts = selection.explain("tests/test_discounts.py")
    assert "runs src/shop/discounts.py:9" in discounts
    assert "tests/conftest.py changed" in discounts
