"""Which old lines stand for new code: checked against what a call really runs."""

from __future__ import annotations

import sys
from types import FrameType
from typing import Any

import pytest
from tests.helpers import GitRepo, build_map

from impacta.baseline import line_changes
from impacta.config import load_config
from impacta.engine import select

BRANCH = "def f(x):\n    if x:\n        return 1\n\n    return 3\n"
COMMENTS = "def f(x):\n    if x:\n        return 1\n    # why\n    # it is\n    return 3\n"
ELSE = "def f(x):\n    if x:\n        x = 0\n\n    # done\n    return x\n"
TRY = (
    "def f(x):\n    try:\n        y = int('a')\n    except KeyError:\n        y = 2\n"
    "    except ValueError:\n        y = 1\n\n    # done\n    return y\n"
)
MATCH = (
    "def f(x):\n    match x:\n        case 1:\n            return 1\n\n"
    "        case _:\n            x = 1\n\n    # done\n    return 1\n"
)
LIST = "def f(x):\n    y = [\n        1,\n        2,\n        3,\n    ]\n    return y\n"
NESTED = (
    "def f(x):\n    class A:\n        def a(self):\n            return 1\n\n"
    "    def b():\n        return A\n\n    # done\n    return b\n"
)
LOOP = (
    "def f(x):\n    while True:\n        for i in range(3):\n            if x:\n"
    "                continue\n\n        # done\n        break\n"
)
MERGED = (
    "def f(x):\n    if x:\n        x = 1\n\n    # other\n    if x == 0:\n        # it is\n"
    "        x = 2\n"
)
GLOBAL = "N = 0\n\n\ndef f(x):\n    global N\n    N = 1\n\n    return N\n"
WITH = (
    "from contextlib import suppress\n\n\ndef f(x):\n    with suppress(KeyError):\n"
    "        if x:\n            x = 1\n\n    # done\n    return 1\n"
)


def _run_by_a_call(source: str) -> set[int]:
    """The lines that ``f(0)`` runs."""
    lines: set[int] = set()

    def trace(frame: FrameType, event: str, _: Any) -> Any:
        if frame.f_code.co_filename != "<f>":
            return None
        if event == "line":
            lines.add(frame.f_lineno)
        return trace

    names: dict[str, Any] = {}
    exec(compile(source, "<f>", "exec"), names)
    before = sys.gettrace()
    sys.settrace(trace)
    try:
        names["f"](0)
    finally:
        sys.settrace(before)
    return lines


def _reached(before: str, old: str, new: str) -> bool:
    """Whether the lines a change stands on are among those that ``f(0)`` runs."""
    assert old in before
    after = before.replace(old, new, 1)
    compile(after, "<f>", "exec")
    change = line_changes("f.py", before, after, old_size=len(before), new_size=len(after))
    return bool(change.old_lines & _run_by_a_call(before))


@pytest.mark.parametrize(
    ("before", "old", "new"),
    [
        # After a branch not taken, before a blank line or a comment.
        (BRANCH, "return 1\n", "return 1\n    x = 2\n"),
        (BRANCH, "return 1\n\n", "return 1\n    x = 2\n"),
        (BRANCH, "return 1\n", "return 2\n    x = 2\n"),
        (COMMENTS, "    # why\n", "    x = 2\n    # why\n"),
        (COMMENTS, "    # why\n", "    x = 2\n"),
        # A branch that was not there, and none of its lines beside code that ran.
        (ELSE, "x = 0\n", "x = 0\n    else:\n        x = 2\n"),
        (ELSE, "x = 0\n", "x = 0\n    elif x == 0:\n        x = 2\n"),
        (TRY, "y = 2\n", "y = 2\n    except (TypeError, ValueError):\n        y = 3\n"),
        (TRY, "y = 1\n", "y = 1\n    finally:\n        x = 2\n"),
        (MATCH, "return 1\n\n", "return 1\n        case 0:\n            x = 2\n\n"),
        (MATCH, "x = 1\n", "x = 1\n    x = 2\n"),
        # At the end of a block: nothing in it follows.
        (LOOP, "continue\n", "continue\n            x = 2\n"),
        (LOOP, "continue\n", "continue\n        x = 2\n"),
        (WITH, "x = 1\n", "x = 1\n        x = 2\n"),
        (NESTED, "return 1\n", "return 1\n        c = 2\n"),
        (NESTED, "return A\n", "return A\n    x = 2\n"),
        # What leaves no trace when it runs.
        (GLOBAL, "    global N\n", ""),
        (LIST, "        2,\n", "        5,\n"),
        (LIST, "        2,\n", ""),
        # A condition that goes: what it held is part of the block before.
        (MERGED, "    if x == 0:\n        # it is\n", ""),
    ],
)
def test_a_change_is_seen_by_who_gets_to_it(before: str, old: str, new: str) -> None:
    assert _reached(before, old, new)


@pytest.mark.parametrize(
    ("before", "old", "new"),
    [
        (BRANCH, "return 1\n", "return 2\n"),
        (BRANCH, "        return 1\n", "        x = 2\n        return 1\n"),
        (ELSE, "x = 0\n", "x = 0\n        x = 2\n"),
        (TRY, "y = 2\n", "y = 2\n        x = 2\n"),
        (MATCH, "            return 1\n", "            x = 2\n            return 1\n"),
        (BRANCH, "return 1\n\n", "return 1\n    # why\n"),
    ],
)
def test_a_change_in_a_branch_not_taken_is_not(before: str, old: str, new: str) -> None:
    assert not _reached(before, old, new)


SOURCE = "def f(x):\n    if x:\n        return 1\n\n    # done\n    x = x + 1\n    return 3\n"


def _with(repo: GitRepo, source: str) -> None:
    repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    repo.write("src/m.py", source)
    repo.write("tests/test_m.py", "from m import f\n\n\ndef test_f():\n    f(0)\n")
    repo.write("tests/test_other.py", "def test_other():\n    pass\n")
    repo.write(
        "pyproject.toml",
        '[project]\nname = "m"\nversion = "0"\n'
        '[tool.pytest.ini_options]\npythonpath = ["src"]\ntestpaths = ["tests"]\n',
    )


def test_a_function_that_was_only_documented(git_repo: GitRepo) -> None:
    empty = 'def f(x):\n    """Do nothing."""\n    n: int\n\n\ndef g():\n    return 1\n'
    _with(git_repo, empty)
    git_repo.commit("start")
    build_map(git_repo)
    git_repo.write("src/m.py", empty.replace("    n: int\n", "    n: int\n    raise KeyError\n"))
    selection = select(load_config(git_repo.root))
    assert {t.path for t in selection.tests} == {"tests/test_m.py::test_f"}


@pytest.mark.parametrize("gone", ["    x = x + 1\n", "    if x:\n        return 1\n"])
def test_lines_taken_out_before_the_map_was_recorded(git_repo: GitRepo, gone: str) -> None:
    _with(git_repo, SOURCE)
    git_repo.commit("start")
    git_repo.write("src/m.py", SOURCE.replace(gone, ""))
    git_repo.commit("less")
    build_map(git_repo)
    selection = select(load_config(git_repo.root), base="HEAD~1")
    assert {t.path for t in selection.tests} == {"tests/test_m.py::test_f"}


def test_empty_functions_laid_out_another_way(git_repo: GitRepo) -> None:
    source = (
        "from typing import overload\n\n\n@overload\ndef f(x: int) -> int:\n    ...\n\n\n"
        "@overload\ndef f(x: str) -> str:\n    ...\n\n\ndef f(x):\n    return x\n\n\n"
        "def hook():\n    ...\n\n\nHOOKS = [f, hook]\n"
    )
    _with(git_repo, source)
    git_repo.commit("start")
    build_map(git_repo)
    git_repo.write("src/m.py", source.replace(":\n    ...\n", ": ...\n"))
    reasons = [reason for t in select(load_config(git_repo.root)).tests for reason in t.reasons]
    assert all(reason.startswith("loads ") for reason in reasons)
