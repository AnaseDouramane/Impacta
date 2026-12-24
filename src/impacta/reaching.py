"""Find the old lines that the tests getting to a change in a function had run.

New code has no coverage: which tests would get to it is what the code around
it says. The statement after it, in the same block, ran for the same tests;
failing that there is the one before, or the header of the block. The lines
right beside the new ones often say nothing: a blank line, a comment, or the
end of a branch no test took.
"""

from __future__ import annotations

import ast
from bisect import bisect_left
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from itertools import pairwise

_Part = ast.stmt | ast.ExceptHandler | ast.match_case
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_DEFINITIONS = (*_FUNCTIONS, ast.ClassDef)
_BLOCKS = ("body", "handlers", "cases", "orelse", "finalbody")


def reaching(
    old: ast.Module,
    new: ast.Module,
    deleted: Collection[int],
    added: Collection[int],
    kept: Mapping[int, int],
) -> tuple[set[int], set[int]]:
    """Lines of the old file run by the tests that get to a change inside a function.

    ``deleted`` lines count in the old file and ``added`` ones in the new, both
    without comments and blank lines; ``kept`` gives the old number of each line
    of the new file that did not change. Of code outside functions it says
    nothing: that runs on import. The second result is the ``added`` lines that
    the first ones stand for.
    """
    search = _Search(sorted(deleted), sorted(added), kept)
    search.compare(old.body, new.body, None)
    return search.found, search.placed


class _Search:
    def __init__(self, deleted: list[int], added: list[int], kept: Mapping[int, int]) -> None:
        self.found: set[int] = set()
        self.placed: set[int] = set()
        self._deleted = deleted
        self._added = added
        self._kept = kept

    def compare(
        self, old: Sequence[_Part], new: Sequence[_Part], before: Collection[int] | None
    ) -> None:
        """Compare two versions of a block.

        ``before`` are the lines that run on the way to it, None outside functions.
        """
        starts = {_start(part): i for i, part in enumerate(old)}
        same = [(-1, -1)]
        for j, part in enumerate(new):
            i = starts.get(self._kept.get(_start(part), 0), -1)
            if i > same[-1][0] and type(old[i]) is type(part):
                same.append((i, j))
        for (i, j), (next_i, next_j) in pairwise([*same, (len(old), len(new))]):
            gone, come = old[i + 1 : next_i], new[j + 1 : next_j]
            if before is not None and any(map(_does_something, [*gone, *come])):
                # What stood there says who got there; or what follows, or comes before.
                # A "def" line does not: who only defines a function sees no change to it.
                beside = [*old[next_i:], *reversed(old[: i + 1])]
                near = [*gone, *(part for part in beside if not isinstance(part, _FUNCTIONS))]
                self.found |= next(filter(None, map(_traces, near)), set(before))
                self.placed.update(*(_among(self._added, part) for part in come))
            for was, now in _same_definitions(gone, come):
                self._look_inside(was, now, before)
        for i, j in same[1:]:
            self._look_inside(old[i], new[j], before)

    def _look_inside(self, old: _Part, new: _Part, before: Collection[int] | None) -> None:
        """Compare two versions of a statement."""
        ends = _span(old)[-1], self._kept.get(_span(new)[-1])  # what followed may be part of it now
        changed = _among(self._deleted, old) or _among(self._added, new) or ends[0] != ends[1]
        if not changed or not _does_something(new):
            return
        inside: Collection[int] | None
        if isinstance(old, _FUNCTIONS):
            inside = _span(old)  # when nothing in it leaves a trace: ask who calls it
        elif before is None:
            inside = None
        else:
            inside = _traces(old) or before
            gone, come = _own(old, self._deleted), _own(new, self._added)
            if (gone or come) and not isinstance(old, ast.ClassDef):
                self.found |= set(inside)
                self.placed |= come
        for name in _BLOCKS:
            self.compare(getattr(old, name, ()), getattr(new, name, ()), inside)


def _own(part: _Part, lines: list[int]) -> set[int]:
    """Those of the sorted ``lines`` that are in no block of a statement: ``else:`` is one."""
    own = set(_among(lines, part))
    for inner in _parts(part) if own else ():
        own.difference_update(_span(inner))
    return own


def runs_anything(block: Iterable[ast.stmt]) -> bool:
    """Whether running a block leaves a trace in the coverage."""
    return any(map(_traces, block))


def _same_definitions(
    gone: Sequence[_Part], come: Sequence[_Part]
) -> Iterator[tuple[_Part, _Part]]:
    """The functions and classes whose first line changed, by their names."""
    named = {(type(part), part.name): part for part in gone if isinstance(part, _DEFINITIONS)}
    for part in come:
        if isinstance(part, _DEFINITIONS) and (type(part), part.name) in named:
            yield named[type(part), part.name], part


def _does_something(part: _Part) -> bool:
    """Whether a statement is more than a docstring or a ``pass``."""
    if isinstance(part, ast.Expr):
        return not isinstance(part.value, ast.Constant)
    return not isinstance(part, ast.Pass)


def _traces(part: _Part) -> set[int]:
    """The lines a test runs when it gets to a statement; none for what is no code."""
    if isinstance(part, ast.Global | ast.Nonlocal) or not _does_something(part):
        return {part.lineno} if isinstance(part, ast.Pass) else set()
    if isinstance(part, ast.AnnAssign) and part.value is None:
        return set()
    if isinstance(part, ast.match_case) and ast.unparse(part.pattern) == "_":
        return set()
    lines = _header(part)
    fixed = isinstance(part, ast.While | ast.If) and isinstance(part.test, ast.Constant)
    if fixed or isinstance(part, ast.Try | ast.TryStar):
        # Python may leave "while True:" and "try:" out of what it runs.
        lines |= next(filter(None, map(_traces, part.body)), set())  # type: ignore[union-attr]
    return lines


def _header(part: _Part) -> set[int]:
    """The lines of a statement before its first block, decorators included."""
    if isinstance(part, ast.ClassDef):
        return set(range(_start(part), part.lineno + 1))
    first = next(iter(_parts(part)), None)
    end = _span(part)[-1] if first is None else max(_start(first) - 1, _start(part))
    return set(range(_start(part), end + 1))


def _parts(part: _Part) -> Iterator[_Part]:
    """What the blocks of a statement hold."""
    for name in _BLOCKS:
        yield from getattr(part, name, ())


def _start(part: _Part) -> int:
    if isinstance(part, ast.match_case):
        return part.pattern.lineno
    decorators: Iterable[ast.expr] = getattr(part, "decorator_list", ())
    return min([part.lineno, *(d.lineno for d in decorators)])


def _span(part: _Part) -> range:
    last: ast.AST = part.body[-1] if isinstance(part, ast.match_case) else part
    return range(_start(part), (getattr(last, "end_lineno", None) or _start(part)) + 1)


def _among(lines: list[int], part: _Part) -> list[int]:
    """Those of the sorted ``lines`` that are in a statement."""
    span = _span(part)
    return lines[bisect_left(lines, span.start) : bisect_left(lines, span.stop)]
