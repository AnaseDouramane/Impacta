"""Who can see an annotation: a type named only there changes nothing by itself.

``def convert(self, param: Parameter) -> Item`` does the same whatever became of
``Parameter`` and ``Item``. Only code that reads annotations can tell: functions
like ``typing.get_type_hints``, and libraries that call them on what they are given.
"""

from __future__ import annotations

import ast

from impacta.calling import last_name

READERS = frozenset(
    {
        *("get_type_hints", "get_annotations", "evaluate_forward_ref", "ForwardRef"),
        *("signature", "from_callable", "getfullargspec", "formatargspec"),
        *("singledispatch", "singledispatchmethod"),
        *("__annotations__", "__annotate__", "__signature__", "__type_params__"),
    }
)
# Methods of lists, sets and mappings: they keep what they are given.
_KEEPING = frozenset(
    {"add", "append", "count", "discard", "extend", "get", "index", "insert", "pop", "remove"}
    | {"setdefault", "update"}
)


def reading_lines(tree: ast.Module) -> frozenset[int]:
    """The lines of functions that read annotations; 0 stands for code outside them."""
    lines: set[int] = set()
    pending: list[tuple[ast.AST, int]] = [(tree, 0)]  # with the statement each is in
    while pending:
        node, statement = pending.pop()
        name = node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", None)
        if name in READERS:
            lines |= {statement, getattr(node, "lineno", 0) if statement else 0}
        inside = statement or isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        for child in ast.iter_child_nodes(node):
            if inside and isinstance(child, ast.stmt):
                pending.append((child, child.lineno))
            elif not isinstance(child, ast.arguments):
                pending.append((child, statement))
    return frozenset(lines)


def handed(tree: ast.Module) -> frozenset[tuple[str, str]]:
    """What is given by name to a call or a decorator: which one (``.run`` for a method), what."""
    found: set[tuple[str, str]] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            found.update((last_name(decorator), node.name) for decorator in node.decorator_list)
        elif isinstance(node, ast.Call):
            called = last_name(node.func)
            if isinstance(node.func, ast.Attribute):
                if called in _KEEPING:
                    continue
                if not isinstance(node.func.value, ast.Name) or node.func.value.id != "self":
                    called = f".{called}"
            pending = [*node.args, *(keyword.value for keyword in node.keywords)]
            while pending:
                given = pending.pop()
                if isinstance(given, ast.Name | ast.Attribute):
                    found.add((called, last_name(given)))
                elif isinstance(given, ast.Tuple | ast.List | ast.Set):
                    pending += given.elts
                elif isinstance(given, ast.Dict):
                    pending += given.values
                elif isinstance(given, ast.Starred | ast.Subscript):
                    pending.append(given.value)
    return frozenset(found)
