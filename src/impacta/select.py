"""Select the tests affected by a set of changed files, from the import graph."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from impacta.cache import ImportCache
from impacta.config import Config
from impacta.discovery import discover_modules
from impacta.git import ChangedFile
from impacta.graph import DependencyGraph, Parser
from impacta.imports import parse_file
from impacta.selectors import SelectionContext, StaticSelector


@dataclass(frozen=True)
class SelectedTest:
    """A test to run and why it was chosen."""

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


def select_tests(
    config: Config,
    changes: Iterable[ChangedFile],
    graph: DependencyGraph | None = None,
    *,
    use_cache: bool = True,
) -> Selection:
    """Choose the test files that depend, directly or not, on the changed files."""
    cache = ImportCache(config.store_path / "imports.json") if use_cache else None
    parse: Parser = cache.parse if cache is not None else parse_file
    if graph is None:
        graph = DependencyGraph.build(
            config.root, discover_modules(config.root, config.source_paths), parse
        )
    context = SelectionContext(config=config, changes=list(changes), graph=graph, parse=parse)
    result = StaticSelector().select(context)
    if cache is not None:
        cache.save()
    return Selection(
        tests=[
            SelectedTest(path=nodeid, reasons=tuple(reasons))
            for nodeid, reasons in sorted(result.tests.items())
        ],
        changed_modules=result.changed_modules,
        affected_modules=result.affected_modules,
        unmapped_files=result.unmapped_files,
        full_suite_reasons=result.full_suite_reasons,
    )
