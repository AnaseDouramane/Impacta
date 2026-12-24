"""Parse each Python source once per selection."""

from __future__ import annotations

import ast
import warnings
from collections import deque

from impacta.discovery import kept


def parse(source: str) -> ast.Module:
    """``ast.parse(source)``, done once per text while ``walks_kept()`` is in effect.

    A selection reads the same file in many places (the change, the import
    tracer, the rules), so the tree is shared: callers may keep what they
    work out on its nodes, but never change the tree itself.
    """
    tree: ast.Module = kept(("ast", source), lambda: parse_quietly(source))
    return tree


def parse_quietly(source: str | bytes, filename: str = "<unknown>") -> ast.Module:
    """``ast.parse``, without what Python has to say about the code (``"\\d"`` in a string).

    It is said when the code runs; here it would only be printed among the
    results, or turn into an error under ``python -W error``.
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return ast.parse(source, filename=filename)


_DEFINITIONS = "_impacta_definitions"


def definitions(tree: ast.AST) -> list[ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef]:
    """Every function and class in ``tree``, in ``ast.walk`` order, found once and kept.

    A definition is a statement, so only statements are walked: the
    expressions, most of the tree, are left alone.
    """
    cached = getattr(tree, _DEFINITIONS, None)
    if cached is not None:
        return cached  # type: ignore[no-any-return]
    found: list[ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef] = []
    pending: deque[ast.AST] = deque([tree])
    while pending:
        for child in ast.iter_child_nodes(pending.popleft()):
            if isinstance(child, ast.stmt | ast.excepthandler | ast.match_case):
                pending.append(child)
                if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                    found.append(child)
    setattr(tree, _DEFINITIONS, found)
    return found
