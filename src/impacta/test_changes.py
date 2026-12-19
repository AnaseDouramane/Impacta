"""Narrow a modified test file down to the tests that actually changed."""

from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator
from typing import TypeGuard

from impacta.parsing import parse


def changed_tests(
    source: str,
    file: str,
    lines: Iterable[int],
    before: tuple[str, set[int]] | None = None,
) -> list[str] | None:
    """Node ids of the tests an edit to a test file can affect.

    A changed line inside a test function selects that test, on either side
    of the edit: ``lines`` are the new lines in ``source``, and ``before`` gives
    the file before the edit with its changed lines, which is where deleted
    lines show. A changed line outside any test (an import, a fixture, a
    helper, a constant) is followed by name to the tests that use it.
    Returns ``None`` when the whole file must run, which is also the answer
    without ``before``: an edit may have deleted lines that cannot be seen.
    """
    if before is None:
        return None
    found = _changed_tests(source, file, lines, before)
    return None if found is None else expand_inherited(source, file, found)


def _changed_tests(
    source: str, file: str, lines: Iterable[int], before: tuple[str, set[int]]
) -> list[str] | None:
    old_source, old_lines = before
    current = set(_inside_tests(source, file, _all_lines(source), partial=True) or [])
    current |= _test_classes(source, file)
    # Code in a test class outside its tests (a helper method, setUp, a class
    # attribute) can reach any test of that class: the whole class runs.
    classes_now, lines = _whole_classes(source, file, set(lines))
    classes_before, old_lines = _whole_classes(old_source, file, set(old_lines))
    whole_classes = [*classes_now, *classes_before]
    new_inside = _inside_tests(source, file, lines)
    old_inside = _inside_tests(old_source, file, old_lines)
    if new_inside is not None and old_inside is not None:
        # A test that no longer exists has nothing left to run.
        found = [*new_inside, *old_inside, *whole_classes]
        return list(dict.fromkeys(t for t in found if t in current))
    from impacta.import_time import changed_tests_by_name

    outside = changed_tests_by_name(file, (old_source, old_lines), (source, lines))
    if outside is None:
        return None
    inner = [
        *(_inside_tests(source, file, lines, partial=True) or []),
        *(_inside_tests(old_source, file, old_lines, partial=True) or []),
    ]
    return list(dict.fromkeys(t for t in [*inner, *outside, *whole_classes] if t in current))


def _whole_classes(source: str, file: str, lines: set[int]) -> tuple[list[str], set[int]]:
    """Test classes ``lines`` touch outside their tests, and the other lines.

    The class is selected as a whole (``file::Class``), so that pytest also runs
    the tests it inherits, which its body does not list.
    """
    try:
        tree = parse(source)
    except SyntaxError:
        return [], lines
    selected: list[str] = []
    rest = set(lines)
    for node in module_statements(tree.body):
        if not is_test_class(node):
            continue
        start = min([node.lineno, *(d.lineno for d in node.decorator_list)])
        span = set(range(start, (node.end_lineno or node.lineno) + 1))
        inside_tests: set[int] = set()
        for item in node.body:
            if _is_test_function(item):
                inside_tests.update(range(_start(item), (item.end_lineno or item.lineno) + 1))
        if (span - inside_tests) & rest:
            selected.append(f"{file}::{node.name}")
            rest -= span
    return selected, rest


def _test_classes(source: str, file: str) -> set[str]:
    try:
        tree = parse(source)
    except SyntaxError:
        return set()
    return {f"{file}::{node.name}" for node in module_statements(tree.body) if is_test_class(node)}


def tests_containing(source: str, file: str, lines: set[int]) -> list[str]:
    """Node ids of the tests in ``source`` that contain any of ``lines``."""
    return expand_inherited(
        source, file, _inside_tests(source, file, set(lines), partial=True) or []
    )


def expand_inherited(source: str, file: str, nodeids: Iterable[str]) -> list[str]:
    """Name each test by the classes pytest runs it in.

    A test method runs in its own class when pytest collects that class,
    and in every subclass in the file, which inherits it. A base class pytest
    does not collect (a mixin: no ``Test`` prefix and no ``TestCase`` base)
    runs its tests only through its subclasses, so its own id would name
    nothing.
    """
    nodeids = list(nodeids)
    try:
        tree = parse(source)
    except SyntaxError:
        return nodeids
    owners = _class_owners(tree)
    expanded: list[str] = []
    for nodeid in nodeids:
        path, _, rest = nodeid.partition("::")
        name, sep, tail = rest.partition("::")
        if path != file or name not in owners:
            expanded.append(nodeid)
            continue
        expanded += [f"{file}::{owner}{sep}{tail}" for owner in owners[name]]
    return list(dict.fromkeys(expanded))


def _class_owners(tree: ast.Module) -> dict[str, list[str]]:
    """For each class in the file, the classes whose tests include its tests."""
    classes = {
        node.name: node for node in module_statements(tree.body) if isinstance(node, ast.ClassDef)
    }
    bases = {name: [_base_name(b) for b in node.bases] for name, node in classes.items()}
    children = {name: [c for c in classes if name in bases[c]] for name in classes}

    def collected(name: str, seen: frozenset[str]) -> bool:
        if name.startswith("Test"):
            return True
        for base in bases[name]:
            if base.endswith("TestCase"):
                return True
            if base in classes and base not in seen and collected(base, seen | {name}):
                return True
        return False

    def owners(name: str, seen: frozenset[str]) -> list[str]:
        found = [name] if collected(name, frozenset()) or not children[name] else []
        for child in children[name]:
            if child not in seen:
                found += owners(child, seen | {child})
        return found

    return {name: list(dict.fromkeys(owners(name, frozenset({name})))) for name in classes}


def _base_name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Subscript):  # Generic[T], Protocol[T]
        return _base_name(node.value)
    return ""


def _all_lines(source: str) -> set[int]:
    return set(range(1, source.count("\n") + 2))


def _inside_tests(
    source: str, file: str, lines: set[int], *, partial: bool = False
) -> list[str] | None:
    """Tests containing ``lines``; ``None`` if a line is outside them, unless ``partial``."""
    try:
        tree = parse(source)
    except SyntaxError:
        return None
    spans: list[tuple[int, int, str]] = []
    for node in module_statements(tree.body):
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


def module_statements(body: list[ast.stmt]) -> Iterator[ast.stmt]:
    """Statements at module level, including those under ``if``, ``try`` and ``with``.

    pytest collects a test defined in such a block (``if sys.platform == ...:``)
    like any other.
    """
    for node in body:
        yield node
        if isinstance(node, ast.If | ast.For | ast.While):
            yield from module_statements(node.body)
            yield from module_statements(node.orelse)
        elif isinstance(node, ast.With | ast.AsyncWith):
            yield from module_statements(node.body)
        elif isinstance(node, ast.Try | ast.TryStar):
            yield from module_statements(node.body)
            for handler in node.handlers:
                yield from module_statements(handler.body)
            yield from module_statements(node.orelse)
            yield from module_statements(node.finalbody)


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
