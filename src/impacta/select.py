"""Select the tests affected by a set of changed files."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from impacta.cache import ImportCache
from impacta.config import Config
from impacta.discovery import discover_modules, discover_test_files, is_test_file, module_for_path
from impacta.git import ChangedFile
from impacta.graph import DependencyGraph, Parser, resolve_import
from impacta.imports import parse_file


@dataclass(frozen=True)
class SelectedTest:
    """A test file to run and why it was chosen."""

    path: str
    reasons: tuple[str, ...]


@dataclass
class Selection:
    """The outcome of a selection."""

    tests: list[SelectedTest] = field(default_factory=list)
    changed_modules: set[str] = field(default_factory=set)
    affected_modules: set[str] = field(default_factory=set)
    unmapped_files: list[str] = field(default_factory=list)
    full_suite_reasons: list[str] = field(default_factory=list)

    @property
    def paths(self) -> list[str]:
        return [test.path for test in self.tests]

    @property
    def needs_full_suite(self) -> bool:
        return bool(self.full_suite_reasons)


def reach_of_test_file(
    root: Path, test_file: PurePosixPath, graph: DependencyGraph, parse: Parser = parse_file
) -> set[str]:
    """Project modules that run when ``test_file`` is imported."""
    current = ".".join(test_file.with_suffix("").parts)
    direct: set[str] = set()
    for statement in parse(root / test_file):
        direct |= resolve_import(statement, current, graph.modules)
    return graph.reachable_from(direct)


def select_tests(
    config: Config,
    changes: Iterable[ChangedFile],
    graph: DependencyGraph | None = None,
    *,
    use_cache: bool = True,
) -> Selection:
    """Choose the test files that depend, directly or not, on the changed files."""
    root = config.root
    cache = ImportCache(config.store_path / "imports.json") if use_cache else None
    parse: Parser = cache.parse if cache is not None else parse_file
    if graph is None:
        graph = DependencyGraph.build(root, discover_modules(root, config.source_paths), parse)
    test_files = discover_test_files(root, config.test_paths)
    test_file_names = {str(path) for path in test_files}

    selection = Selection()
    changed_tests: set[str] = set()
    for change in changes:
        if change.path in test_file_names:
            changed_tests.add(change.path)
            continue
        module = module_for_path(change.path, config.source_paths)
        if module is not None and module in graph.modules:
            selection.changed_modules.add(module)
        elif is_test_file(PurePosixPath(change.path)) and change.status == "deleted":
            continue
        else:
            selection.unmapped_files.append(change.path)
        if change.status in ("deleted", "renamed"):
            gone = change.old_path if change.status == "renamed" else change.path
            gone_module = module_for_path(gone or "", config.source_paths)
            if gone_module is not None:
                selection.full_suite_reasons.append(
                    f"module {gone_module} was removed; its importers cannot be traced yet"
                )

    selection.affected_modules = graph.affected_by(selection.changed_modules)
    for test_file in test_files:
        path = str(test_file)
        reasons: list[str] = []
        if path in changed_tests:
            reasons.append("test file changed")
        reach = reach_of_test_file(root, test_file, graph, parse)
        reasons.extend(
            f"depends on {module}" for module in sorted(reach & selection.changed_modules)
        )
        if reasons:
            selection.tests.append(SelectedTest(path=path, reasons=tuple(reasons)))
    if cache is not None:
        cache.save()
    return selection
