"""Inject small, realistic bugs into specific lines of code.

Each mutant changes one expression on one line, the kind of slip a person
or a coding agent makes: an inverted comparison, an off-by-one constant, a
swapped operator, a dropped return value. The rest of the file keeps its
exact text, so a line-level diff shows only the mutated line.
"""

from __future__ import annotations

import ast
import random
from collections.abc import Callable, Iterator
from dataclasses import dataclass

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
                mutant.operator not in used_operators or len(used_operators) == len(OPERATORS)
            )
            if strict and not fresh:
                continue
            chosen.append(mutant)
            used_lines.add((mutant.path, mutant.line))
            used_operators.add(mutant.operator)
    return chosen


def _nodes(tree: ast.AST) -> Iterator[ast.AST]:
    # Skip docstrings and annotations: mutating them changes nothing at runtime.
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue
        yield node
