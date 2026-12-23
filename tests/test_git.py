from collections.abc import Callable
from pathlib import Path

import pytest

from helpers import GitRepo
from impacta.git import (
    ChangedFile,
    GitError,
    changed_files,
    changed_lines,
    ignored,
    parse_name_status,
    parse_unified_diff,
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


@pytest.mark.parametrize("read", [changed_files, changed_lines, working_tree_changes])
def test_ref_that_git_would_read_as_an_option(repo: GitRepo, read: Callable[..., object]) -> None:
    repo.write("src/app/core.py", "VALUE = 2\n")
    with pytest.raises(GitError, match="not a git ref"):
        read(repo.root, "--output=README.md")
    assert (repo.root / "README.md").read_text(encoding="utf-8") == "# demo\n"


def test_head_that_git_would_read_as_an_option(repo: GitRepo) -> None:
    for read in (changed_files, changed_lines):
        with pytest.raises(GitError, match="not a git ref"):
            read(repo.root, "HEAD", "--output=README.md")


@pytest.mark.parametrize("read", [changed_files, changed_lines, working_tree_changes])
def test_path_is_not_taken_for_a_ref(repo: GitRepo, read: Callable[..., object]) -> None:
    with pytest.raises(GitError, match="src"):
        read(repo.root, "src")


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


def _lines(repo: GitRepo, base: str) -> dict[str, tuple[set[int], set[int]]]:
    return {
        (change.old_path or change.new_path or ""): (change.old_lines, change.new_lines)
        for change in changed_lines(repo.root, base)
    }


@pytest.fixture
def numbered(git_repo: GitRepo) -> GitRepo:
    git_repo.write("mod.py", "".join(f"line{n} = {n}\n" for n in range(1, 11)))
    git_repo.commit("numbered lines")
    return git_repo


def _edit(
    repo: GitRepo, transform: dict[int, str | None], insert: dict[int, str] | None = None
) -> None:
    lines = (repo.root / "mod.py").read_text().splitlines()
    out: list[str] = []
    for number, text in enumerate(lines, start=1):
        if insert and number in insert:
            out.append(insert[number])
        replacement = transform.get(number, text)
        if replacement is not None:
            out.append(replacement)
    (repo.root / "mod.py").write_text("\n".join(out) + "\n")


def test_modified_lines_use_old_numbering(numbered: GitRepo) -> None:
    _edit(numbered, {3: "line3 = 'changed'", 7: "line7 = 'changed'"})
    assert _lines(numbered, "HEAD") == {"mod.py": ({3, 7}, {3, 7})}


def test_deleted_lines(numbered: GitRepo) -> None:
    _edit(numbered, {4: None, 5: None})
    old, new = _lines(numbered, "HEAD")["mod.py"]
    assert old == {4, 5}
    assert new == set()


def test_inserted_lines_touch_their_neighbours(numbered: GitRepo) -> None:
    _edit(numbered, {}, insert={6: "inserted = True"})
    old, new = _lines(numbered, "HEAD")["mod.py"]
    assert old == {5, 6}
    assert new == {6}


def test_insertion_at_top_of_file(numbered: GitRepo) -> None:
    _edit(numbered, {}, insert={1: "import os"})
    old, _ = _lines(numbered, "HEAD")["mod.py"]
    assert old == {1}


def test_new_and_deleted_files(numbered: GitRepo) -> None:
    base = numbered.git("rev-parse", "HEAD")
    numbered.write("new.py", "a = 1\nb = 2\n")
    numbered.remove("mod.py")
    numbered.commit()
    changes = {(c.old_path, c.new_path): c for c in changed_lines(numbered.root, base, "HEAD")}
    assert changes[(None, "new.py")].new_lines == {1, 2}
    assert changes[("mod.py", None)].old_lines == set(range(1, 11))


def test_renamed_file_with_edit(numbered: GitRepo) -> None:
    base = numbered.git("rev-parse", "HEAD")
    _edit(numbered, {2: "line2 = 'renamed'"})
    numbered.rename("mod.py", "pkg/renamed.py")
    numbered.commit()
    (change,) = changed_lines(numbered.root, base, "HEAD")
    assert (change.old_path, change.new_path) == ("mod.py", "pkg/renamed.py")
    assert change.old_lines == {2}


def test_paths_with_spaces_and_unicode(numbered: GitRepo) -> None:
    base = numbered.git("rev-parse", "HEAD")
    numbered.write("dir name/caffè.py", "x = 1\n")
    numbered.commit()
    (change,) = changed_lines(numbered.root, base, "HEAD")
    assert change.new_path == "dir name/caffè.py"


def test_changed_lines_survive_files_in_another_encoding(repo: GitRepo) -> None:
    (repo.root / "src/app/core.py").write_bytes(b'VALUE = 1\nSYMBOL = "\x80"\n')
    [change] = changed_lines(repo.root, "HEAD")
    assert change.new_path == "src/app/core.py"
    assert change.new_lines == {2}


def test_content_that_looks_like_a_header_is_content() -> None:
    diff = (
        "diff --git a/query.sql b/query.sql\n"
        "--- a/query.sql\n"
        "+++ b/query.sql\n"
        "@@ -1,2 +1,2 @@\n"
        "--- old comment\n"
        "-diff --git a/x b/x\n"
        "+++ new comment\n"
        "+@@ -9 +9 @@\n"
        "@@ -8 +8 @@\n"
        "-a\n"
        "+b\n"
    )
    (change,) = parse_unified_diff(diff)
    assert (change.old_path, change.new_path) == ("query.sql", "query.sql")
    assert (change.old_lines, change.new_lines) == ({1, 2, 8}, {1, 2, 8})


def test_names_git_quotes() -> None:
    diff = (
        'diff --git "a/caff\\303\\250.py" "b/t\\303\\250.py"\n'
        'rename from "caff\\303\\250.py"\n'
        'rename to "t\\303\\250.py"\n'
    )
    (change,) = parse_unified_diff(diff)
    assert (change.old_path, change.new_path) == ("caffè.py", "tè.py")


def test_ignored_paths_need_not_exist(repo: GitRepo) -> None:
    repo.write(".gitignore", "*.local\n")
    assert ignored(repo.root, ["a.local", "src/b.local", "README.md"]) == {"a.local", "src/b.local"}
    assert ignored(repo.root, []) == set()
