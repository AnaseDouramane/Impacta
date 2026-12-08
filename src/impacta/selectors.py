"""Selection strategies: each one maps changes to the tests they can affect.

A strategy returns candidates keyed by pytest node id. A node id is either a
test file (``tests/test_cart.py``) or a single test
(``tests/test_cart.py::test_total``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Protocol

from impacta.config import Config
from impacta.coverage_select import select_by_coverage
from impacta.discovery import discover_test_files, is_test_file, module_for_path
from impacta.git import ChangedFile, FileLineChanges, GitError, run_git
from impacta.graph import DependencyGraph, Parser, resolve_import
from impacta.store import CoverageMap


@dataclass
class SelectionContext:
    """Everything a strategy may look at."""

    config: Config
    changes: Sequence[ChangedFile]
    graph: DependencyGraph
    parse: Parser
    line_changes: Sequence[FileLineChanges] = ()
    store: CoverageMap | None = None


@dataclass
class SelectorResult:
    """Tests a strategy picked, plus anything it could not decide on."""

    tests: dict[str, list[str]] = field(default_factory=dict)  # node id -> reasons
    changed_modules: set[str] = field(default_factory=set)
    affected_modules: set[str] = field(default_factory=set)
    unmapped_files: list[str] = field(default_factory=list)
    full_suite_reasons: list[str] = field(default_factory=list)
    fallback_files: dict[str, str] = field(default_factory=dict)
    never_imported: list[str] = field(default_factory=list)

    def add(self, nodeid: str, reason: str) -> None:
        reasons = self.tests.setdefault(nodeid, [])
        if reason not in reasons:
            reasons.append(reason)


class Selector(Protocol):
    """A way of mapping changes to tests."""

    name: str

    def select(self, context: SelectionContext) -> SelectorResult: ...


def reach_of_test_file(context: SelectionContext, test_file: PurePosixPath) -> set[str]:
    """Project modules that run when ``test_file`` is imported."""
    current = ".".join(test_file.with_suffix("").parts)
    direct: set[str] = set()
    for statement in context.parse(context.config.root / test_file):
        direct |= resolve_import(statement, current, context.graph.modules)
    return context.graph.reachable_from(direct)


class StaticSelector:
    """File-level selection from the import graph."""

    name = "static"

    def select(self, context: SelectionContext) -> SelectorResult:
        config = context.config
        graph = context.graph
        test_files = discover_test_files(config.root, config.test_paths)
        test_file_names = {str(path) for path in test_files}

        result = SelectorResult()
        changed_tests: set[str] = set()
        for change in context.changes:
            if change.path in test_file_names:
                changed_tests.add(change.path)
                continue
            module = module_for_path(change.path, config.source_paths, config.root)
            if module is not None and module in graph.modules:
                result.changed_modules.add(module)
            elif is_test_file(PurePosixPath(change.path)) and change.status == "deleted":
                continue
            else:
                result.unmapped_files.append(change.path)
            if change.status in ("deleted", "renamed"):
                gone = change.old_path if change.status == "renamed" else change.path
                gone_module = module_for_path(gone or "", config.source_paths, config.root)
                if gone_module is not None:
                    result.full_suite_reasons.append(
                        f"module {gone_module} was removed; its importers cannot be traced yet"
                    )

        result.affected_modules = graph.affected_by(result.changed_modules)
        for test_file in test_files:
            path = str(test_file)
            if path in changed_tests:
                result.add(path, "test file changed")
            reach = reach_of_test_file(context, test_file)
            for module in sorted(reach & result.changed_modules):
                result.add(path, f"depends on {module}")
        return result


class CoverageSelector:
    """Line-level selection from the coverage map."""

    name = "coverage"

    def select(self, context: SelectionContext) -> SelectorResult:
        result = SelectorResult()
        if context.store is None:
            result.fallback_files = {change.path: "no coverage map" for change in context.changes}
            return result
        store = context.store
        root = context.config.root

        def read_source(path: str) -> str | None:
            if store.commit is None:
                return None
            try:
                return run_git(root, "show", f"{store.commit}:{path}")
            except GitError:
                return None

        config = context.config

        def is_source(path: str) -> bool:
            file = PurePosixPath(path)
            if is_test_file(file) or file.name == "conftest.py":
                return False
            return module_for_path(path, config.source_paths, root) is not None

        coverage = select_by_coverage(store, context.line_changes, read_source, is_source)
        for nodeid, reasons in coverage.tests.items():
            for reason in reasons:
                result.add(nodeid, reason)
        result.fallback_files = dict(coverage.fallback)
        result.never_imported = list(coverage.never_imported)
        return result
