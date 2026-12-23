"""Selection strategies: each one maps changes to the tests they can affect.

A strategy returns candidates keyed by test id. A test id is either a test
file (``tests/test_cart.py``) or a single test (``tests/test_cart.py::test_total``),
whatever the language (see ``impacta.languages``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Protocol

from impacta.config import Config
from impacta.coverage_select import select_by_coverage
from impacta.git import ChangedFile, FileLineChanges
from impacta.graph import DependencyGraph
from impacta.languages import Analysis, Language
from impacta.store import CoverageMap


@dataclass
class SelectionContext:
    """Everything a strategy may look at."""

    config: Config
    changes: Sequence[ChangedFile]
    analysis: Analysis
    line_changes: Sequence[FileLineChanges] = ()
    store: CoverageMap | None = None

    @property
    def language(self) -> Language:
        return self.analysis.language

    @property
    def graph(self) -> DependencyGraph:
        return self.analysis.graph


@dataclass
class SelectorResult:
    """Tests a strategy picked, plus anything it could not decide on."""

    tests: dict[str, list[str]] = field(default_factory=dict)  # node id -> reasons
    changed_modules: set[str] = field(default_factory=set)
    affected_modules: set[str] = field(default_factory=set)
    unmapped_files: list[str] = field(default_factory=list)
    full_suite_reasons: list[str] = field(default_factory=list)
    fallback_files: dict[str, str] = field(default_factory=dict)
    signatures: set[str] = field(default_factory=set)  # files where one changed
    never_imported: list[str] = field(default_factory=list)

    def add(self, nodeid: str, reason: str) -> None:
        reasons = self.tests.setdefault(nodeid, [])
        if reason not in reasons:
            reasons.append(reason)


class Selector(Protocol):
    """A way of mapping changes to tests."""

    name: str

    def select(self, context: SelectionContext) -> SelectorResult: ...


class StaticSelector:
    """File-level selection from the import graph."""

    name = "static"

    def select(self, context: SelectionContext) -> SelectorResult:
        config = context.config
        language = context.language
        test_files = language.test_files(config.root, config.test_paths)
        test_file_names = {str(path) for path in test_files}

        result = SelectorResult()
        changed_tests: set[str] = set()
        for change in context.changes:
            if change.path in test_file_names:
                changed_tests.add(change.path)
                continue
            module = language.module_for_path(change.path, config)
            if module is not None and module in context.graph.modules:
                result.changed_modules.add(module)
            elif language.is_test_file(PurePosixPath(change.path)) and change.status == "deleted":
                continue
            else:
                result.unmapped_files.append(change.path)
            if change.status in ("deleted", "renamed"):
                gone = change.old_path if change.status == "renamed" else change.path
                gone_module = language.module_for_path(gone or "", config)
                if gone_module is not None:
                    result.full_suite_reasons.append(
                        f"module {gone_module} was removed; its importers cannot be traced yet"
                    )
                elif change.status == "renamed" and gone and gone not in result.unmapped_files:
                    # Whatever named the file by its old path now finds nothing there.
                    result.unmapped_files.append(gone)

        changed = result.changed_modules
        if changed:  # the import graph is built only when a module changed
            result.affected_modules = context.graph.affected_by(changed)
        for test_file in test_files:
            path = str(test_file)
            if path in changed_tests:
                result.add(path, "test file changed")
            if changed:
                for module in sorted(context.analysis.reach_into(test_file, changed)):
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
        read_source = store.baseline_text
        config = context.config

        def is_source(path: str) -> bool:
            return context.language.is_source_file(path, config)

        def read_current(path: str) -> str | None:
            try:
                return (config.root / path).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                return None

        coverage = select_by_coverage(
            store,
            context.line_changes,
            read_source,
            is_source,
            context.language.function_spans,
            read_current,
            context.language.inert_signature_lines,
            context.language.docstring_lines,
            context.language.read_docstring_lines(config),
        )
        for nodeid, reasons in coverage.tests.items():
            for reason in reasons:
                result.add(nodeid, reason)
        result.fallback_files = dict(coverage.fallback)
        result.never_imported = list(coverage.never_imported)
        result.signatures = set(coverage.signatures)
        return result
