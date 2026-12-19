"""Build the import graph of a project."""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from impacta.discovery import Module
from impacta.imports import ImportStatement, absolute_module, parse_file

Parser = Callable[[Path], list[ImportStatement]]


@dataclass
class DependencyGraph:
    """Which project modules import which, in both directions.

    Only imports that run are edges. Imports under ``if TYPE_CHECKING:`` are
    kept apart in ``type_checking_imports``, since changing their target
    cannot break the importing module at runtime.
    """

    modules: dict[str, Module]
    imports: dict[str, set[str]] = field(default_factory=dict)
    type_checking_imports: dict[str, set[str]] = field(default_factory=dict)
    dependents: dict[str, set[str]] = field(default_factory=dict)

    @classmethod
    def build(
        cls, root: Path, modules: Mapping[str, Module], parse: Parser = parse_file
    ) -> DependencyGraph:
        graph = cls(modules=dict(modules))
        for name, module in graph.modules.items():
            runtime: set[str] = set()
            typing_only: set[str] = set()
            for statement in parse(root / module.path):
                targets = resolve_import(
                    statement, name, graph.modules, is_package=module.is_package
                )
                (typing_only if statement.type_checking else runtime).update(targets)
            runtime.discard(name)
            graph.imports[name] = runtime
            graph.type_checking_imports[name] = typing_only - runtime - {name}
        graph.dependents = _reverse(graph.imports, graph.modules)
        return graph

    @classmethod
    def from_edges(
        cls, modules: Mapping[str, Module], imports: Mapping[str, Iterable[str]]
    ) -> DependencyGraph:
        """A graph from edges a language found its own way: module -> modules it imports."""
        graph = cls(modules=dict(modules))
        for name in graph.modules:
            graph.imports[name] = {t for t in imports.get(name, ()) if t in graph.modules} - {name}
            graph.type_checking_imports[name] = set()
        graph.dependents = _reverse(graph.imports, graph.modules)
        return graph

    def imports_of(self, module: str) -> set[str]:
        """Modules that ``module`` imports directly."""
        return set(self.imports.get(module, ()))

    def dependents_of(self, module: str) -> set[str]:
        """Modules that import ``module`` directly."""
        return set(self.dependents.get(module, ()))

    def affected_by(self, changed: Iterable[str]) -> set[str]:
        """Every module whose behaviour can change when ``changed`` modules change.

        Walks the reverse edges transitively. A change to a package's
        ``__init__`` also affects every module inside the package, because
        importing any of them runs that ``__init__`` first.
        """
        pending = deque(module for module in changed if module in self.modules)
        affected: set[str] = set()
        while pending:
            module = pending.popleft()
            if module in affected:
                continue
            affected.add(module)
            pending.extend(self.dependents_of(module) - affected)
            if self.modules[module].is_package:
                prefix = f"{module}."
                pending.extend(
                    name
                    for name in self.modules
                    if name.startswith(prefix) and name not in affected
                )
        return affected

    def reaching(self, targets: Iterable[str]) -> set[str]:
        """Every module whose import runs one of ``targets``: ``reachable_from`` turned around.

        A module is in the result exactly when ``reachable_from`` it meets ``targets``.
        """
        children: dict[str, set[str]] = defaultdict(set)
        for name in self.modules:
            for parent in parent_packages(name, self.modules):
                children[parent].add(name)
        pending = deque(module for module in targets if module in self.modules)
        found: set[str] = set()
        while pending:
            module = pending.popleft()
            if module in found:
                continue
            found.add(module)
            pending.extend(self.dependents.get(module, set()) - found)
            pending.extend(children.get(module, set()) - found)
        return found

    def reachable_from(self, modules: Iterable[str]) -> set[str]:
        """Every module that runs when ``modules`` are imported, including parent packages."""
        pending = deque(module for module in modules if module in self.modules)
        reached: set[str] = set()
        while pending:
            module = pending.popleft()
            if module in reached:
                continue
            reached.add(module)
            pending.extend(self.imports_of(module) - reached)
            pending.extend(p for p in parent_packages(module, self.modules) if p not in reached)
        return reached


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


def _reverse(edges: Mapping[str, set[str]], nodes: Collection[str]) -> dict[str, set[str]]:
    reverse: dict[str, set[str]] = defaultdict(set)
    for source, targets in edges.items():
        for target in targets:
            reverse[target].add(source)
    return {node: reverse.get(node, set()) for node in nodes}
