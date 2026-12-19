"""Parse each Python source once per selection."""

from __future__ import annotations

import ast

from impacta.discovery import kept


def parse(source: str) -> ast.Module:
    """``ast.parse(source)``, done once per text while ``walks_kept()`` is in effect.

    A selection reads the same file in many places (the change, the import
    tracer, the rules), so the tree is shared: callers may keep what they
    work out on its nodes, but never change the tree itself.
    """
    tree: ast.Module = kept(("ast", source), lambda: ast.parse(source))
    return tree
