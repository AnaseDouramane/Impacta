"""Build the import graph of a project."""

from __future__ import annotations

from collections.abc import Collection

from impacta.imports import ImportStatement, absolute_module


def resolve_import(
    statement: ImportStatement,
    current_module: str,
    known_modules: Collection[str],
    *,
    is_package: bool = False,
) -> set[str]:
    """Return the project modules an import statement depends on.

    - ``import a.b`` depends on ``a.b``, or on its longest known prefix.
    - ``from pkg import sub`` depends on ``pkg.sub`` when that is a module.
    - ``from pkg import name`` depends on ``pkg`` when ``name`` is defined or
      re-exported by ``pkg/__init__.py``. The edges of ``pkg`` then lead to the
      module that really defines ``name``.

    Modules outside the project (the standard library, third-party packages)
    are ignored.
    """
    base = absolute_module(statement, current_module, is_package=is_package)
    if base is None:
        return set()
    targets: set[str] = set()
    if statement.names:
        for name in statement.names:
            submodule = f"{base}.{name}" if base else name
            if name != "*" and submodule in known_modules:
                targets.add(submodule)
            elif base in known_modules:
                targets.add(base)
    else:
        prefix = _longest_known_prefix(base, known_modules)
        if prefix is not None:
            targets.add(prefix)
    return targets


def parent_packages(module: str, known_modules: Collection[str]) -> list[str]:
    """Packages whose ``__init__`` runs when ``module`` is imported, outermost first."""
    parts = module.split(".")
    parents = (".".join(parts[:end]) for end in range(1, len(parts)))
    return [parent for parent in parents if parent in known_modules]


def _longest_known_prefix(name: str, known_modules: Collection[str]) -> str | None:
    parts = name.split(".")
    for end in range(len(parts), 0, -1):
        candidate = ".".join(parts[:end])
        if candidate in known_modules:
            return candidate
    return None
