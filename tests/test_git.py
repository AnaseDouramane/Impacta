from pathlib import Path

import pytest

from helpers import GitRepo
from impacta.git import (
    ChangedFile,
    GitError,
    changed_files,
    parse_name_status,
    working_tree_changes,
)


@pytest.fixture
def repo(git_repo: GitRepo) -> GitRepo:
    git_repo.write("src/app/core.py", "VALUE = 1\n")
    git_repo.write("src/app/old_name.py", "def helper():\n    return 'unchanged content'\n")
    git_repo.write("README.md", "# demo\n")
    git_repo.commit("initial")
    return git_repo


def test_modified_file(repo: GitRepo) -> None:
    base = repo.git("rev-parse", "HEAD")
    repo.write("src/app/core.py", "VALUE = 2\n")
    repo.commit()
    assert changed_files(repo.root, base) == [ChangedFile("src/app/core.py", "modified")]


def test_added_file(repo: GitRepo) -> None:
    base = repo.git("rev-parse", "HEAD")
    repo.write("src/app/new.py", "NEW = True\n")
    repo.commit()
    assert changed_files(repo.root, base) == [ChangedFile("src/app/new.py", "added")]


def test_deleted_file(repo: GitRepo) -> None:
    base = repo.git("rev-parse", "HEAD")
    repo.remove("README.md")
    repo.commit()
    assert changed_files(repo.root, base) == [ChangedFile("README.md", "deleted")]


def test_renamed_file(repo: GitRepo) -> None:
    base = repo.git("rev-parse", "HEAD")
    repo.rename("src/app/old_name.py", "src/app/new_name.py")
    repo.commit()
    assert changed_files(repo.root, base) == [
        ChangedFile("src/app/new_name.py", "renamed", old_path="src/app/old_name.py")
    ]


def test_paths_with_spaces(repo: GitRepo) -> None:
    base = repo.git("rev-parse", "HEAD")
    repo.write("docs/release notes.md", "notes\n")
    repo.commit()
    assert changed_files(repo.root, base) == [ChangedFile("docs/release notes.md", "added")]


def test_results_are_sorted(repo: GitRepo) -> None:
    base = repo.git("rev-parse", "HEAD")
    repo.write("z.py")
    repo.write("a.py")
    repo.commit()
    assert [change.path for change in changed_files(repo.root, base)] == ["a.py", "z.py"]


def test_no_changes(repo: GitRepo) -> None:
    assert changed_files(repo.root, "HEAD") == []


def test_unknown_ref_raises(repo: GitRepo) -> None:
    with pytest.raises(GitError, match="does-not-exist"):
        changed_files(repo.root, "does-not-exist")


def test_not_a_repository_raises(tmp_path: Path) -> None:
    with pytest.raises(GitError):
        changed_files(tmp_path, "HEAD~1")


def test_parse_name_status_handles_copies() -> None:
    output = "C075\0a.py\0b.py\0M\0c.py\0"
    assert parse_name_status(output) == [
        ChangedFile("b.py", "added"),
        ChangedFile("c.py", "modified"),
    ]


def test_parse_name_status_rejects_unknown_codes() -> None:
    with pytest.raises(GitError, match="unexpected"):
        parse_name_status("X\0a.py\0")


def test_working_tree_includes_unstaged_changes(repo: GitRepo) -> None:
    repo.write("src/app/core.py", "VALUE = 3\n")
    assert working_tree_changes(repo.root) == [ChangedFile("src/app/core.py", "modified")]


def test_working_tree_includes_staged_changes(repo: GitRepo) -> None:
    repo.write("src/app/staged.py", "STAGED = True\n")
    repo.git("add", "src/app/staged.py")
    assert working_tree_changes(repo.root) == [ChangedFile("src/app/staged.py", "added")]


def test_working_tree_includes_untracked_files(repo: GitRepo) -> None:
    repo.write("src/app/untracked.py", "NEW = True\n")
    assert working_tree_changes(repo.root) == [ChangedFile("src/app/untracked.py", "added")]


def test_working_tree_skips_ignored_files(repo: GitRepo) -> None:
    repo.write(".gitignore", "*.log\n")
    repo.commit("ignore logs")
    repo.write("debug.log", "noise\n")
    assert working_tree_changes(repo.root) == []


def test_working_tree_against_older_base(repo: GitRepo) -> None:
    base = repo.git("rev-parse", "HEAD")
    repo.write("src/app/committed.py", "A = 1\n")
    repo.commit()
    repo.write("src/app/core.py", "VALUE = 4\n")
    assert working_tree_changes(repo.root, base) == [
        ChangedFile("src/app/committed.py", "added"),
        ChangedFile("src/app/core.py", "modified"),
    ]


def test_working_tree_clean(repo: GitRepo) -> None:
    assert working_tree_changes(repo.root) == []
