import random
import sys
from pathlib import Path

import pytest

from helpers import GitRepo
from impacta.baseline import (
    FileState,
    changed_files,
    line_changes,
    line_map,
    python_trivia,
    scan,
    stat_all,
    unified_diff,
)
from impacta.git import changed_lines


def _write(root: Path, name: str, text: str) -> None:
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(text, encoding="utf-8")


def test_scan_without_git_skips_tool_and_environment_directories(tmp_path: Path) -> None:
    _write(tmp_path, "src/app.py", "x = 1\n")
    _write(tmp_path, ".venv/lib/site.py", "y = 1\n")
    _write(tmp_path, "env/pyvenv.cfg", "home = /usr\n")
    _write(tmp_path, "env/lib/z.py", "z = 1\n")
    _write(tmp_path, "pkg.egg-info/PKG-INFO", "Name: pkg\n")
    _write(tmp_path, "__pycache__/app.cpython-313.pyc", "")
    _write(tmp_path, ".impacta/map.sqlite", "")
    _write(tmp_path, ".coverage", "")  # written again by each run that measures
    _write(tmp_path, ".coverage.host.123.abc", "")
    _write(tmp_path, ".coveragerc", "[run]\n")
    manifest = scan(tmp_path, skip=[".impacta"])
    assert set(manifest) == {"src/app.py", ".coveragerc"}


def test_scan_follows_gitignore_in_a_repository(git_repo: GitRepo) -> None:
    git_repo.write(".gitignore", "generated/\n")
    git_repo.write("src/app.py", "x = 1\n")
    git_repo.write("generated/out.py", "y = 1\n")
    git_repo.commit("init")
    git_repo.write("src/new.py", "z = 1\n")  # untracked, not ignored: counts
    assert set(scan(git_repo.root)) == {".gitignore", "src/app.py", "src/new.py"}


def test_scan_reuses_hashes_of_untouched_files(tmp_path: Path) -> None:
    _write(tmp_path, "a.py", "x = 1\n")
    first = scan(tmp_path)
    fake = {"a.py": FileState("not-a-real-hash", first["a.py"].size, first["a.py"].mtime_ns)}
    assert scan(tmp_path, fake)["a.py"].sha == "not-a-real-hash"  # not read again
    _write(tmp_path, "a.py", "x = 22\n")
    assert scan(tmp_path, fake)["a.py"].sha != "not-a-real-hash"


def test_changed_files_between_manifests(tmp_path: Path) -> None:
    _write(tmp_path, "keep.py", "a\n")
    _write(tmp_path, "edit.py", "a\n")
    _write(tmp_path, "gone.py", "a\n")
    old = scan(tmp_path)
    _write(tmp_path, "edit.py", "b\n")
    (tmp_path / "gone.py").unlink()
    _write(tmp_path, "new.py", "a\n")
    new = scan(tmp_path, old)
    assert [(c.path, c.status) for c in changed_files(old, new)] == [
        ("edit.py", "modified"),
        ("gone.py", "deleted"),
        ("new.py", "added"),
    ]


def _git_style(old: str, new: str) -> tuple[set[int], set[int]]:
    change = line_changes("f.py", old, new, old_size=len(old), new_size=len(new))
    return change.old_lines, change.new_lines


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("a\nb\nc\n", "a\nB\nc\n"),  # replace
        ("a\nb\nc\n", "a\nb\nx\nc\n"),  # insert
        ("a\nb\nc\n", "a\nc\n"),  # delete
        ("a\nb\nc\n", "x\na\nb\nc\n"),  # insert at the top
        ("a\nb\nc\n", "a\nb\nc\nd\n"),  # append
    ],
)
def test_line_changes_match_git_diff(git_repo: GitRepo, old: str, new: str) -> None:
    git_repo.write("f.py", old)
    git_repo.commit("old")
    git_repo.write("f.py", new)
    (expected,) = changed_lines(git_repo.root, "HEAD")
    assert _git_style(old, new) == (expected.old_lines, expected.new_lines)


def test_added_and_deleted_files_change_every_line() -> None:
    added = line_changes("f.py", None, "a\nb\n", old_size=None, new_size=4)
    assert (added.old_path, added.new_path, added.new_lines) == (None, "f.py", {1, 2})
    deleted = line_changes("f.py", "a\nb\n", None, old_size=4, new_size=None)
    assert (deleted.old_path, deleted.new_path, deleted.old_lines) == ("f.py", None, {1, 2})


def test_unreadable_text_changes_every_line() -> None:
    change = line_changes("f.bin", None, None, old_size=3, new_size=3)
    assert change.old_lines and change.new_lines


def test_random_edits_keep_unchanged_lines_unchanged() -> None:
    """What selection and renumbering rely on, checked on many random edits.

    Every old line outside ``old_lines`` maps to an equal line of the new
    text, and every new line outside ``new_lines`` comes from one.
    """
    rng = random.Random(7)
    words = ["a", "b", "c", "return x", "pass", "", "def f():"]
    for _ in range(120):
        old = [rng.choice(words) for _ in range(rng.randint(0, 25))]
        new = list(old)
        for _ in range(rng.randint(1, 4)):
            position = rng.randint(0, len(new))
            action = rng.choice(["insert", "delete", "replace"])
            if action == "insert" or not new:
                new.insert(position, rng.choice(words))
            elif action == "delete":
                del new[min(position, len(new) - 1)]
            else:
                new[min(position, len(new) - 1)] = rng.choice(words)
        old_text, new_text = "\n".join(old) + "\n", "\n".join(new) + "\n"
        change = line_changes(
            "f.txt", old_text, new_text, old_size=len(old_text), new_size=len(new_text)
        )
        # Python leaves out blank lines (and comments), which never run.
        python = line_changes(
            "f.py", old_text, new_text, old_size=len(old_text), new_size=len(new_text)
        )
        # (an inserted blank line no longer stands in for its old neighbours).
        assert python.old_lines <= change.old_lines
        assert all(not new[n - 1] for n in change.new_lines - python.new_lines)
        mapping = line_map("m.py", old_text, new_text)
        old_lines, new_lines = old_text.splitlines(), new_text.splitlines()
        for number in range(1, len(old_lines) + 1):
            if number not in change.old_lines:
                assert number in mapping
                assert new_lines[mapping[number] - 1] == old_lines[number - 1]
        sources = set(mapping.values())
        for number in range(1, len(new_lines) + 1):
            if number not in change.new_lines:
                assert number in sources


def test_a_line_that_starts_no_test_keeps_its_tests_in_the_map() -> None:
    """Whatever selection takes as unchanged, the map must carry over: nothing else would."""
    rng = random.Random(7)
    lines = ["x = 1", "x = 1  # a", "x = 1  # b", "y = 2", "y = 2  # a", "# a", "# b", ""]
    lines += ["if x:  # a\n    y = 3", "if x:  # b\n    y = 3  # c", '"""\n# a\n"""']
    lines += [f'def f():\n    """{doc}"""\n    return 1' for doc in ("A.", "B.")]
    for _ in range(300):
        old = [rng.choice(lines) for _ in range(rng.randrange(1, 12))]
        new = list(old)
        for _ in range(rng.randrange(1, 4)):
            position = rng.randrange(len(new) + 1)
            if rng.random() < 0.3:
                new.insert(position, rng.choice(lines))
            elif rng.random() < 0.3 and len(new) > 1:
                del new[min(position, len(new) - 1)]
            else:
                new[min(position, len(new) - 1)] = rng.choice(lines)
        old_text, new_text = "\n".join(old) + "\n", "\n".join(new) + "\n"
        change = line_changes(
            "m.py", old_text, new_text, old_size=len(old_text), new_size=len(new_text)
        )
        mapping = line_map("m.py", old_text, new_text)
        was, now = old_text.splitlines(), new_text.splitlines()
        for number in set(range(1, len(was) + 1)) - change.old_lines:
            if number in (python_trivia(old_text) or set()):
                continue
            assert number in mapping, (old_text, new_text, number)
            code = was[number - 1].split("  #")[0]
            assert now[mapping[number] - 1].split("  #")[0] == code


def test_without_git_difflib_still_keeps_unchanged_lines(monkeypatch: pytest.MonkeyPatch) -> None:
    from impacta import baseline

    monkeypatch.setattr(baseline, "_git_hunks", lambda pairs: None)
    old, new = "a\nb\nc\nd\n", "a\nx\nc\nd\ne\n"
    change = line_changes("f.py", old, new, old_size=len(old), new_size=len(new))
    # The insertion after line 4 counts the lines around it, as git -U0 would.
    assert (change.old_lines, change.new_lines) == ({2, 4, 5}, {2, 5})
    assert line_map("m.py", old, new) == {1: 1, 3: 3, 4: 4}


def test_form_feeds_do_not_split_lines() -> None:
    old = "a\n\x0c\nb = 1\n"
    new = "a\n\x0c\nb = 2\n"
    change = line_changes("f.py", old, new, old_size=len(old), new_size=len(new))
    assert change.old_lines == {3}  # as Python numbers it, not str.splitlines


def test_lines_end_as_python_ends_them() -> None:
    old = "a\rb\r\nc = 1\n"
    new = "a\rb\r\nc = 2\n"
    change = line_changes("f.py", old, new, old_size=len(old), new_size=len(new))
    assert change.old_lines == {3}
    assert line_map("m.py", old, new) == {1: 1, 2: 2}


def test_many_files_are_diffed_in_one_call() -> None:
    from impacta.baseline import diff_many

    pairs = [("a\nb\n", "a\nc\n"), ("x\n", "x\n"), ("1\n", "1\n2\n")]
    assert diff_many(pairs) == [
        [("equal", 0, 1, 0, 1), ("replace", 1, 2, 1, 2)],
        [("equal", 0, 1, 0, 1)],
        [("equal", 0, 1, 0, 1), ("insert", 1, 1, 1, 2)],
    ]


def test_unified_diff_reads_like_git() -> None:
    diff = unified_diff("f.py", "a\nb\n", "a\nc\n")
    assert "--- a/f.py" in diff
    assert "-b" in diff
    assert "+c" in diff


def test_stat_all_notices_an_edit(tmp_path: Path) -> None:
    _write(tmp_path, "a.py", "x = 1\n")
    before = stat_all(tmp_path)
    _write(tmp_path, "a.py", "x = 100\n")
    assert stat_all(tmp_path) != before


def test_python_trivia_is_blank_and_comment_lines_outside_strings() -> None:
    from impacta.baseline import python_trivia

    source = (
        "# -*- coding: latin-1 -*-\n"
        "x = 1\n"
        "\n"
        "# a comment\n"
        's = """\n'
        "# in a string\n"
        "\n"
        '"""\n'
        "def f():\n"
        "    # indented\n"
        "    return x  # trailing\n"
    )
    assert python_trivia(source) == {3, 4, 10}
    assert python_trivia("def f(:\n\n  (\n") is None
    # The function stands on one line, what decorates it on others.
    assert python_trivia('@doc("""\n\n# text\n""")\ndef f(): pass\n\n') == {6}


def test_comment_only_edits_change_no_python_line() -> None:
    old = "def f():\n    return 1\n"
    new = "# header\ndef f():\n    # why\n    return 1\n\n# end\n"
    change = line_changes("m.py", old, new, old_size=len(old), new_size=len(new))
    assert not change.old_lines and not change.new_lines
    # The same text is not Python elsewhere: every inserted line counts.
    other = line_changes("m.txt", old, new, old_size=len(old), new_size=len(new))
    assert other.new_lines


@pytest.mark.parametrize(
    ("old", "new", "lines"),
    [
        ("x = f(1)  # noqa: A1  # why\n", "x = f(1)  # why\n", set()),
        ("x = f(1)  # noqa\n", "x = f(1)\n", set()),
        ("x = f(1)  # noqa\n", "x = f(2)  # noqa\n", {1}),
        ("if a:  # one\n    b()\n", "if a:  # two\n    c()\n", {2}),
        ("x = [\n    1,  # one\n]\n", "x = [\n    1,  # first\n    # more\n]\n", set()),
        ("x = '#a'\n", "x = '#b'\n", {1}),
        ('x = """\na  # b\n"""\n', 'x = """\na  # c\n"""\n', {2}),
        ("# coding: utf-8\nx = 1\n", "# coding: latin-1\nx = 1\n", {1}),
        ("x = 1  # a\n)\n", "x = 1  # b\n)\n", {1}),  # not Python: every line counts
    ],
)
def test_a_comment_at_the_end_of_a_line_is_no_change(old: str, new: str, lines: set[int]) -> None:
    assert _old_lines(old, new) == lines


def test_code_turned_into_a_comment_is_a_change() -> None:
    old = "def f():\n    return 1\n"
    new = "def f():\n    # return 1\n    return 2\n"
    change = line_changes("m.py", old, new, old_size=len(old), new_size=len(new))
    assert change.old_lines == {2}


def _old_lines(old: str, new: str) -> set[int]:
    from impacta.baseline import line_changes

    return line_changes("m.py", old, new, old_size=len(old), new_size=len(new)).old_lines


NESTED = '''def handler(app):
    """Build the request handler."""
    setting = app.setting

    async def serve(request):
        answer = request.upper()
        return answer

    return serve


def other():
    return 2
'''


def test_code_inserted_at_the_top_of_a_body_runs_with_its_first_statement() -> None:
    # A line added at the start of FastAPI's request handler runs on requests,
    # not when routes are set up: the nested def line runs then.
    added = NESTED.replace(
        "    async def serve(request):\n", "    async def serve(request):\n        log(request)\n"
    )
    assert _old_lines(NESTED, added) == {6}
    # After a docstring: the first statement below it.
    added = NESTED.replace(
        '"""Build the request handler."""\n', '"""Build the request handler."""\n    check(app)\n'
    )
    assert 3 in _old_lines(NESTED, added)
    assert 1 not in _old_lines(NESTED, added)
    # A new parameter line counts for the same lines: the function's callers.
    multi = NESTED.replace("def handler(app):", "def handler(\n    app,\n):")
    added = multi.replace("    app,\n", "    app,\n    debug=False,\n")
    assert _old_lines(multi, added) == {5}


def test_code_inserted_at_the_end_of_a_block_is_not_the_next_definition() -> None:
    added = NESTED.replace("    return serve\n", "    return serve\n    cleanup()\n")
    assert 9 in _old_lines(NESTED, added)
    assert 12 not in _old_lines(NESTED, added)
    tight = NESTED.replace("    return serve\n\n\ndef other", "    return serve\ndef other")
    added = tight.replace("    return serve\n", "    return serve\n    cleanup()\n")
    assert _old_lines(tight, added) == {9}
    # Inside nothing: both neighbours, as before.
    added = NESTED.replace("def other():", "VALUE = 1\n\n\ndef other():")
    assert 12 in _old_lines(NESTED, added)


@pytest.mark.skipif(
    sys.platform == "win32", reason="Windows has no change time a program cannot set"
)
def test_code_only_a_type_checker_reads_stands_for_no_line() -> None:
    # humanize loads its modules when a test first uses them: that test ran the
    # line "if TYPE_CHECKING:", and an import added below it changes nothing for it.
    old = "import os\n\nif TYPE_CHECKING:\n    import re\nelse:\n    re = None\n\nX = 1\n"
    assert _old_lines(old, old.replace("    import re", "    import ast\n    import re")) == set()
    assert _old_lines(old, old.replace("import re\n", "import re\n    import ast\n")) == set()
    assert _old_lines(old, old.replace("else:\n", "else:\n    y = 1\n")) == {5, 6}
    block = "if TYPE_CHECKING:\n    import ast\n\n"
    assert _old_lines(old, old.replace("X = 1", block + "X = 1")) == set()
    assert _old_lines(old, old.replace("X = 1", block + "Y = 1\nX = 1")) == {7, 8}


def test_an_edit_that_keeps_size_and_modification_time_is_seen(tmp_path: Path) -> None:
    import os

    from impacta.baseline import scan

    target = tmp_path / "calc.py"
    target.write_text("def f():\n    return 3\n")
    before = scan(tmp_path)
    stat = target.stat()
    target.write_text("def f():\n    return 4\n")  # same size
    os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))  # and the old mtime back
    after = scan(tmp_path, before)
    assert after["calc.py"].sha != before["calc.py"].sha
