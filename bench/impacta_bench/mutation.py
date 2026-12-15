"""Inject small, realistic bugs into specific lines of code.

Each mutant changes one expression on one line, the kind of slip a person
or a coding agent makes: an inverted comparison, an off-by-one constant, a
swapped operator, a dropped return value. The rest of the file keeps its
exact text, so a line-level diff shows only the mutated line.

A multi-line mutant combines several of them, on different lines and, when
the commit allows, in different files: closer to an agent's change that is
wrong in more than one place.

Mutants can also go into the test side of a project, outside the tests
themselves: fixtures, helpers, ``conftest.py``, setup methods. There a
mutant may also delete a whole statement, which leaves a diff with no new
line at all.
"""

from __future__ import annotations

import ast
import random
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
from typing import Protocol

_COMPARE_SWAP: dict[type[ast.cmpop], type[ast.cmpop]] = {
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.Lt: ast.GtE,
    ast.GtE: ast.Lt,
    ast.Gt: ast.LtE,
    ast.LtE: ast.Gt,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
    ast.Is: ast.IsNot,
    ast.IsNot: ast.Is,
}
_BINOP_SWAP: dict[type[ast.operator], type[ast.operator]] = {
    ast.Add: ast.Sub,
    ast.Sub: ast.Add,
    ast.Mult: ast.Add,
    ast.Div: ast.Mult,
    ast.FloorDiv: ast.Mult,
    ast.Mod: ast.Mult,
}


@dataclass(frozen=True)
class Mutant:
    """One single-line change to a file."""

    path: str
    line: int
    start: int  # byte offsets within the line
    end: int
    operator: str
    original: str
    replacement: str

    @property
    def id(self) -> str:
        return f"{self.path}:{self.line}:{self.start}:{self.operator}"

    def apply(self, source: str) -> str:
        """Return ``source`` with the mutation applied."""
        lines = source.splitlines(keepends=True)
        raw = lines[self.line - 1].encode("utf-8")
        segment = raw[self.start : self.end].decode("utf-8")
        if segment != self.original:
            raise ValueError(f"{self.id}: expected {self.original!r}, found {segment!r}")
        lines[self.line - 1] = (
            raw[: self.start] + self.replacement.encode("utf-8") + raw[self.end :]
        ).decode("utf-8")
        return "".join(lines)

    @property
    def paths(self) -> tuple[str, ...]:
        return (self.path,)

    @property
    def size(self) -> int:
        return 1

    def apply_to(self, root: Path) -> None:
        """Mutate the file under ``root`` in place."""
        target = root / self.path
        target.write_text(self.apply(target.read_text(encoding="utf-8")), encoding="utf-8")
        clear_cache(target)


@dataclass(frozen=True)
class MultiMutant:
    """Several single-line mutants applied together, each on its own line."""

    parts: tuple[Mutant, ...]
    operator: str = "multi"

    def __post_init__(self) -> None:
        lines = {(part.path, part.line) for part in self.parts}
        if len(self.parts) < 2 or len(lines) != len(self.parts):
            raise ValueError("a multi-line mutant needs two or more parts on distinct lines")

    @property
    def id(self) -> str:
        return "multi:" + "+".join(part.id for part in self.parts)

    @property
    def path(self) -> str:
        return self.parts[0].path

    @property
    def line(self) -> int:
        return self.parts[0].line

    @property
    def paths(self) -> tuple[str, ...]:
        return tuple(sorted({part.path for part in self.parts}))

    @property
    def size(self) -> int:
        return len(self.parts)

    def apply_to(self, root: Path) -> None:
        """Mutate every file under ``root`` in place."""
        ordered = sorted(self.parts, key=lambda part: part.path)
        for path, parts in groupby(ordered, key=lambda part: part.path):
            target = root / path
            source = target.read_text(encoding="utf-8")
            for part in parts:  # distinct lines: offsets on other lines do not move
                source = part.apply(source)
            target.write_text(source, encoding="utf-8")
            clear_cache(target)


Operator = Callable[[ast.AST], ast.AST | None]


def _compare(node: ast.AST) -> ast.AST | None:
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        swapped = _COMPARE_SWAP.get(type(node.ops[0]))
        if swapped:
            return ast.Compare(left=node.left, ops=[swapped()], comparators=node.comparators)
    return None


def _binop(node: ast.AST) -> ast.AST | None:
    if isinstance(node, ast.BinOp):
        swapped = _BINOP_SWAP.get(type(node.op))
        if swapped:
            return ast.BinOp(left=node.left, op=swapped(), right=node.right)
    return None


def _boolop(node: ast.AST) -> ast.AST | None:
    if isinstance(node, ast.BoolOp):
        other = ast.Or() if isinstance(node.op, ast.And) else ast.And()
        return ast.BoolOp(op=other, values=node.values)
    return None


def _drop_not(node: ast.AST) -> ast.AST | None:
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return node.operand
    return None


def _constant(node: ast.AST) -> ast.AST | None:
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool):
            return ast.Constant(not node.value)
        if isinstance(node.value, int):
            return ast.Constant(node.value + 1)
    return None


def _return_none(node: ast.AST) -> ast.AST | None:
    if isinstance(node, ast.Return) and node.value is not None:
        if isinstance(node.value, ast.Constant) and node.value.value is None:
            return None
        return ast.Return(value=ast.Constant(None))
    return None


OPERATORS: dict[str, Operator] = {
    "compare": _compare,
    "arithmetic": _binop,
    "boolean": _boolop,
    "drop-not": _drop_not,
    "constant": _constant,
    "return-none": _return_none,
}


def find_mutants(source: str, path: str, lines: set[int]) -> list[Mutant]:
    """Every mutant whose target sits entirely on one of ``lines``."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    found: list[Mutant] = []
    for node in _nodes(tree):
        line = getattr(node, "lineno", None)
        if line not in lines or getattr(node, "end_lineno", None) != line:
            continue
        original = ast.get_source_segment(source, node)
        start: int = getattr(node, "col_offset", 0)
        end: int = getattr(node, "end_col_offset", None) or start
        if original is None:
            continue
        for name, operator in OPERATORS.items():
            mutated = operator(node)
            if mutated is None:
                continue
            replacement = ast.unparse(mutated)
            if replacement == original:
                continue
            found.append(
                Mutant(
                    path=path,
                    line=line,
                    start=start,
                    end=end,
                    operator=name,
                    original=original,
                    replacement=replacement,
                )
            )
    return sorted(found, key=lambda m: (m.line, m.start, m.operator))


DELETE = "delete-statement"
# Statements whose deletion leaves valid code and a different behaviour.
_DELETABLE = (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Expr, ast.Return)


def find_deletions(source: str, path: str, lines: set[int]) -> list[Mutant]:
    """Mutants that delete a one-line statement on ``lines``, where its block keeps another."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    raw_lines = source.splitlines(keepends=True)
    found = []
    for node in ast.walk(tree):
        for field_name in ("body", "orelse", "finalbody"):
            block = getattr(node, field_name, None)
            if not isinstance(block, list) or len(block) < 2:
                continue
            for statement in block:
                line = getattr(statement, "lineno", None)
                if (
                    not isinstance(statement, _DELETABLE)
                    or line not in lines
                    or statement.end_lineno != line
                    or _is_docstring(statement, block)
                ):
                    continue
                text = raw_lines[line - 1]
                if text.strip() != ast.get_source_segment(source, statement):
                    continue  # not alone on its line
                found.append(
                    Mutant(
                        path=path,
                        line=line,
                        start=0,
                        end=len(text.encode("utf-8")),
                        operator=DELETE,
                        original=text,
                        replacement="",
                    )
                )
    return sorted(found, key=lambda m: m.line)


def _is_docstring(statement: ast.stmt, block: list[ast.stmt]) -> bool:
    return (
        statement is block[0]
        and isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Constant)
        and isinstance(statement.value.value, str)
    )


def outside_tests(source: str) -> set[int]:
    """Lines of a test-side file that are not inside a test function or method."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    every = set(range(1, source.count("\n") + 2))
    inside: set[int] = set()

    def is_test(node: ast.AST) -> bool:
        return isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith(
            "test"
        )

    for node in tree.body:
        members = node.body if isinstance(node, ast.ClassDef) else [node]
        for member in members:
            if is_test(member):
                start = min([member.lineno, *(d.lineno for d in member.decorator_list)])  # type: ignore[attr-defined]
                inside.update(range(start, (member.end_lineno or member.lineno) + 1))
    return every - inside


def choose(mutants: list[Mutant], count: int, seed: int) -> list[Mutant]:
    """A reproducible sample that spreads over different lines and operators."""
    rng = random.Random(seed)
    pool = list(mutants)
    rng.shuffle(pool)
    chosen: list[Mutant] = []
    used_lines: set[tuple[str, int]] = set()
    used_operators: set[str] = set()
    for strict in (True, False):
        for mutant in pool:
            if len(chosen) == count:
                return chosen
            if mutant in chosen:
                continue
            fresh = (mutant.path, mutant.line) not in used_lines and (
                # >= rather than ==: deletions are one operator more than OPERATORS.
                mutant.operator not in used_operators or len(used_operators) >= len(OPERATORS)
            )
            if strict and not fresh:
                continue
            chosen.append(mutant)
            used_lines.add((mutant.path, mutant.line))
            used_operators.add(mutant.operator)
    return chosen


def clear_cache(target: Path) -> None:
    """Drop the file's cached bytecode: Python could reuse it for a same-size edit."""
    for cached in (target.parent / "__pycache__").glob(f"{target.stem}.*.pyc"):
        cached.unlink(missing_ok=True)


def combine(mutants: list[Mutant], size: int, count: int, seed: int) -> list[MultiMutant]:
    """Up to ``count`` multi-line mutants of ``size`` parts, reproducibly.

    Each picks its parts from different lines, preferring different files, so a
    selection has to account for every place the change went wrong.
    """
    lines = {(m.path, m.line) for m in mutants}
    size = min(size, len(lines))
    if size < 2 or count < 1:
        return []
    rng = random.Random(f"multi-{seed}")
    combined: list[MultiMutant] = []
    seen: set[str] = set()
    for _ in range(count * 10):
        if len(combined) == count:
            break
        pool = list(mutants)
        rng.shuffle(pool)
        parts: list[Mutant] = []
        for strict in (True, False):
            for mutant in pool:
                if len(parts) == size:
                    break
                taken = {(p.path, p.line) for p in parts}
                if (mutant.path, mutant.line) in taken:
                    continue
                if strict and mutant.path in {p.path for p in parts}:
                    continue
                parts.append(mutant)
        candidate = MultiMutant(tuple(sorted(parts, key=lambda m: (m.path, m.line, m.start))))
        if candidate.id not in seen:
            seen.add(candidate.id)
            combined.append(candidate)
    return combined


AnyMutant = Mutant | MultiMutant


class Change(Protocol):
    """Anything the benchmark can apply to a working tree and select tests for."""

    @property
    def id(self) -> str: ...

    @property
    def paths(self) -> tuple[str, ...]: ...

    def apply_to(self, root: Path) -> None: ...


def _nodes(tree: ast.AST) -> Iterator[ast.AST]:
    # Skip docstrings and annotations: mutating them changes nothing at runtime.
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue
        yield node
