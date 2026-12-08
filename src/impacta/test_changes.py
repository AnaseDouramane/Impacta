"""Narrow a modified test file down to the tests that actually changed."""

from __future__ import annotations

import ast
from collections.abc import Iterable
from typing import TypeGuard


def changed_tests(
    source: str,
    file: str,
    lines: Iterable[int],
    before: tuple[str, set[int]] | None = None,
) -> list[str] | None:
    """Node ids of the tests an edit to a test file can affect.

    A changed line inside a test function selects that test. A changed line
    outside any test (an import, a fixture, a helper, a constant) is followed by
    name to the tests that use it, when ``before`` gives the file before the
    edit with its changed lines. Returns ``None`` when the whole file must run.
    """
    lines = set(lines)
    inside = _inside_tests(source, file, lines)
    if inside is not None or before is None:
        return inside
    from impacta.import_time import changed_tests_by_name

    outside = changed_tests_by_name(file, before, (source, lines))
    if outside is None:
        return None
    inner = _inside_tests(source, file, lines, partial=True) or []
    return list(dict.fromkeys([*inner, *outside]))


def _inside_tests(
    source: str, file: str, lines: set[int], *, partial: bool = False
) -> list[str] | None:
    """Tests containing ``lines``; ``None`` if a line is outside them, unless ``partial``."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    spans: list[tuple[int, int, str]] = []
    for node in tree.body:
        if _is_test_function(node):
            spans.append((_start(node), node.end_lineno or node.lineno, f"{file}::{node.name}"))
        elif is_test_class(node):
            for item in node.body:
                if _is_test_function(item):
                    nodeid = f"{file}::{node.name}::{item.name}"
                    spans.append((_start(item), item.end_lineno or item.lineno, nodeid))
    selected: list[str] = []
    for line in sorted(lines):
        owner = next((nodeid for start, end, nodeid in spans if start <= line <= end), None)
        if owner is None:
            if partial:
                continue
            return None
        if owner not in selected:
            selected.append(owner)
    return selected


def _is_test_function(node: ast.stmt) -> TypeGuard[ast.FunctionDef | ast.AsyncFunctionDef]:
    return isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith("test")


def is_test_class(node: ast.stmt) -> TypeGuard[ast.ClassDef]:
    """Whether pytest collects tests from this class.

    A ``Test*`` class, or a ``unittest.TestCase`` subclass under any name: a class
    with bases and ``test*`` methods is taken to be one.
    """
    if not isinstance(node, ast.ClassDef):
        return False
    if node.name.startswith("Test"):
        return True
    return bool(node.bases) and any(_is_test_function(item) for item in node.body)


def _start(node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    return min([node.lineno, *(decorator.lineno for decorator in node.decorator_list)])
