"""Narrow a modified test file down to the tests that actually changed."""

from __future__ import annotations

import ast
from collections.abc import Iterable
from typing import TypeGuard


def changed_tests(source: str, file: str, lines: Iterable[int]) -> list[str] | None:
    """Node ids of the test functions containing ``lines``.

    Returns ``None`` when a changed line sits outside any test function
    (imports, fixtures, helpers, module constants): such a change can affect
    every test in the file, so the whole file must run.
    """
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
    for line in sorted(set(lines)):
        owner = next((nodeid for start, end, nodeid in spans if start <= line <= end), None)
        if owner is None:
            return None
        if owner not in selected:
            selected.append(owner)
    return selected


def _is_test_function(node: ast.stmt) -> TypeGuard[ast.FunctionDef | ast.AsyncFunctionDef]:
    return isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith("test")


def _start(node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    return min([node.lineno, *(decorator.lineno for decorator in node.decorator_list)])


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
