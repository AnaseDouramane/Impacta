"""Combine the selection strategies into one answer: which tests to run."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath

from impacta.budget import apply_budget
from impacta.config import Config
from impacta.git import (
    ChangedFile,
    FileLineChanges,
    GitError,
    changed_lines,
    run_git,
    working_tree_changes,
)
from impacta.languages import Analysis, Language, language_for
from impacta.llm.client import LLMClient
from impacta.llm.usage import Prices
from impacta.noncode import runtime_changes
from impacta.ordering import order_tests
from impacta.references import find_references
from impacta.results import TestResult
from impacta.rules import is_in_scope
from impacta.select import SelectedTest
from impacta.selectors import (
    CoverageSelector,
    SelectionContext,
    SelectorResult,
    StaticSelector,
)
from impacta.status import map_status
from impacta.store import MAP_FILENAME, CoverageMap


@dataclass
class EngineSelection:
    """The tests to run for a change, and how they were chosen."""

    tests: list[SelectedTest] = field(default_factory=list)
    strategy: str = "static"
    base: str = "HEAD"
    map_commit: str | None = None
    changed_files: list[str] = field(default_factory=list)
    unmapped_files: list[str] = field(default_factory=list)
    fallback_files: dict[str, str] = field(default_factory=dict)
    never_imported: list[str] = field(default_factory=list)  # no test imported these files
    ignored_files: list[str] = field(default_factory=list)
    non_code_changes: dict[str, str] = field(default_factory=dict)  # path -> kind
    references: dict[str, list[str]] = field(default_factory=dict)  # changed -> files naming it
    llm: dict[str, object] | None = None  # what the model was asked and what it added
    full_suite_reasons: list[str] = field(default_factory=list)
    flaky_tests: list[str] = field(default_factory=list)
    dropped_by_budget: list[str] = field(default_factory=list)
    estimated_seconds: float | None = None

    @property
    def nodeids(self) -> list[str]:
        return [test.path for test in self.tests]

    @property
    def needs_full_suite(self) -> bool:
        return bool(self.full_suite_reasons)

    @property
    def untraced_changes(self) -> list[str]:
        """Non-Python changes that can affect tests but that no Python file names."""
        return [path for path in self.non_code_changes if not self.references.get(path)]

    def explain(self, nodeid: str) -> tuple[str, ...]:
        """Why a test was selected (empty if it was not)."""
        for test in self.tests:
            if test.path == nodeid:
                return test.reasons
        return ()

    def to_dict(self) -> dict[str, object]:
        """A JSON-friendly view of the selection."""
        return {
            "base": self.base,
            "strategy": self.strategy,
            "map_commit": self.map_commit,
            "full_suite": self.needs_full_suite,
            "full_suite_reasons": self.full_suite_reasons,
            "changed_files": self.changed_files,
            "unmapped_files": self.unmapped_files,
            "fallback_files": self.fallback_files,
            "never_imported": self.never_imported,
            "ignored_files": self.ignored_files,
            "non_code_changes": self.non_code_changes,
            "references": self.references,
            "untraced_changes": self.untraced_changes,
            "llm": self.llm,
            "flaky_tests": self.flaky_tests,
            "dropped_by_budget": self.dropped_by_budget,
            "estimated_seconds": self.estimated_seconds,
            "tests": [{"nodeid": t.path, "reasons": list(t.reasons)} for t in self.tests],
        }


def select(
    config: Config,
    base: str = "HEAD",
    *,
    use_map: bool = True,
    budget_seconds: float | None = None,
    llm: LLMClient | None = None,
    llm_prices: Prices | None = None,
    llm_note: str | None = None,
) -> EngineSelection:
    """Select the tests affected by the changes between ``base`` and the working tree.

    With a usable coverage map, changed lines select individual tests, and
    the import graph covers what the map cannot answer for (new files,
    import-time code, files the map does not know). Without one, the import
    graph decides alone, at file level.
    """
    root = config.root
    language = language_for(config)
    analysis = language.analyze(config)
    selection = EngineSelection(base=base)
    changes = _drop_ignored(working_tree_changes(root, base), config, selection)
    line_changes: list[FileLineChanges] = []
    precise_test_code: set[str] = set()

    store = _open_usable_map(config) if use_map else None
    try:
        if store is None:
            static = StaticSelector().select(
                SelectionContext(config=config, changes=changes, analysis=analysis)
            )
            _merge(selection, static, coverage=None)
        else:
            selection.strategy = "coverage+static"
            selection.map_commit = store.commit
            map_commit = store.commit or "HEAD"
            changes, line_changes = _changes_since_map(root, base, map_commit, changes)
            changes = _drop_ignored(changes, config, selection)
            line_changes = [
                c
                for c in line_changes
                if not is_ignored(c.new_path or c.old_path or "", config.ignore)
            ]
            context = SelectionContext(
                config=config,
                changes=changes,
                analysis=analysis,
                line_changes=line_changes,
                store=store,
            )
            coverage = CoverageSelector().select(context)
            traced = analysis.trace_fallbacks(store, line_changes, coverage.fallback_files)
            for nodeid, reasons in traced.items():
                for reason in reasons:
                    coverage.add(nodeid, reason)
            in_diff = {c.old_path for c in line_changes} | {c.new_path for c in line_changes}
            needs_static = [
                change
                for change in changes
                if change.path in coverage.fallback_files
                or change.path not in in_diff
                # A changed test file can hold new tests, which no map knows.
                or language.is_test_file(PurePosixPath(change.path))
            ]
            context.changes = needs_static
            static = StaticSelector().select(context)
            selection.fallback_files = dict(coverage.fallback_files)
            selection.never_imported = list(coverage.never_imported)
            _explain_fallbacks(static, coverage.fallback_files, config, language)
            since = store.commit or base
            precise_test_code = _test_code_answered(store, line_changes, coverage, analysis)
            _narrow_changed_test_files(static, line_changes, analysis, since, precise_test_code)
            _add_tests_new_since_map(static, store, analysis, since)
            _add_users_of_changed_test_modules(static, store, line_changes, coverage, analysis)
            _merge(selection, static, coverage=coverage)
    finally:
        if store is not None:
            store.close()
        analysis.save()
    selection.changed_files = sorted({change.path for change in changes})
    selection.non_code_changes = runtime_changes(
        [path for path in selection.unmapped_files if not language.is_rule_file(path)],
        config.test_paths,
    )
    _trace_references(selection, analysis)
    _apply_rules(selection, changes, line_changes, analysis, precise_test_code)
    _drop_deleted_tests(selection, config)
    if selection.untraced_changes and not selection.needs_full_suite:
        if llm is not None:
            _ask_model(selection, config, base, llm, llm_prices)
        elif llm_note:
            selection.llm = {"skipped": llm_note}
    results, flaky = _history(config)
    selection.tests = order_tests(selection.tests, results)
    if budget_seconds is not None and not selection.needs_full_suite:
        fitted = apply_budget(selection.tests, results, budget_seconds, flaky)
        selection.tests = fitted.kept
        selection.dropped_by_budget = [test.path for test in fitted.dropped]
        selection.estimated_seconds = round(fitted.estimated_seconds, 3)
    selection.flaky_tests = [
        test.path
        for test in selection.tests
        if test.path in flaky or any(n.startswith(f"{test.path}::") for n in flaky)
    ]
    return selection


def _history(config: Config) -> tuple[dict[str, TestResult], set[str]]:
    if not (config.store_path / MAP_FILENAME).is_file():
        return {}, set()
    with CoverageMap.open(config) as store:
        return store.test_results(), store.flaky_tests()


def _trace_references(selection: EngineSelection, analysis: Analysis) -> None:
    """Add the tests that reach code naming a changed data file, template or fixture."""
    if not selection.non_code_changes:
        return
    config = analysis.config
    language = analysis.language
    searched = language.source_files(config.root, (*config.source_paths, *config.test_paths))
    selection.references = find_references(
        config.root, selection.non_code_changes, searched, config.test_paths
    )
    selected = {test.path: list(test.reasons) for test in selection.tests}
    test_files = {str(path) for path in language.test_files(config.root, config.test_paths)}
    for changed, files in selection.references.items():
        for file in files:
            if file in test_files:
                selected.setdefault(file, []).append(f"reads {changed}")
                continue
            module = language.module_for_path(file, config)
            if module is None:
                continue
            static = StaticSelector().select(
                SelectionContext(
                    config=config, changes=[ChangedFile(file, "modified")], analysis=analysis
                )
            )
            for nodeid in static.tests:
                selected.setdefault(nodeid, []).append(f"uses {module}, which reads {changed}")
    selection.tests = [
        SelectedTest(path=nodeid, reasons=tuple(dict.fromkeys(why)))
        for nodeid, why in sorted(selected.items())
    ]


def _ask_model(
    selection: EngineSelection,
    config: Config,
    base: str,
    llm: LLMClient,
    prices: Prices | None = None,
) -> None:
    """Let a model add tests for changes nothing else could trace. It cannot remove any."""
    from impacta.llm.cache import CachedClient
    from impacta.llm.context import build_context
    from impacta.llm.decide import ask_for_tests
    from impacta.llm.usage import MeteredClient

    untraced = {path: selection.non_code_changes[path] for path in selection.untraced_changes}
    context = build_context(config, untraced, selection.nodeids, base)
    with CoverageMap.open(config) as store:
        client = MeteredClient(CachedClient(llm, store), store, prices)
        outcome = ask_for_tests(client, context, set(selection.nodeids))
    completion = outcome.completion
    selection.llm = {
        "model": llm.model,
        "asked_about": list(untraced),
        "added": outcome.added,
        "rejected": outcome.rejected,
        "confidence": outcome.confidence,
        "error": outcome.error,
        "input_tokens": completion.input_tokens if completion else 0,
        "output_tokens": completion.output_tokens if completion else 0,
        "seconds": round(completion.seconds, 3) if completion else 0.0,
        "cached": completion.cached if completion else False,
        "cost": prices.cost(completion) if prices and completion else None,
    }
    if outcome.added:
        selection.tests = [
            *selection.tests,
            *(
                SelectedTest(path=nodeid, reasons=(f"model: {reason}",))
                for nodeid, reason in outcome.added.items()
            ),
        ]


def is_ignored(path: str, patterns: tuple[str, ...]) -> bool:
    """Whether ``path`` matches one of the configured ``ignore`` globs."""
    return any(fnmatch(path, pattern) for pattern in patterns)


def _drop_ignored(
    changes: list[ChangedFile], config: Config, selection: EngineSelection
) -> list[ChangedFile]:
    kept = []
    for change in changes:
        if is_ignored(change.path, config.ignore):
            if change.path not in selection.ignored_files:
                selection.ignored_files.append(change.path)
        else:
            kept.append(change)
    selection.ignored_files.sort()
    return kept


def _apply_rules(
    selection: EngineSelection,
    changes: list[ChangedFile],
    line_changes: list[FileLineChanges],
    analysis: Analysis,
    precise_test_code: Collection[str] = (),
) -> None:
    """Widen the selection for changes the strategies cannot trace, and add always-run tests."""
    config = analysis.config
    language = analysis.language

    def contents(path: str) -> tuple[str | None, str | None]:
        try:
            before: str | None = run_git(config.root, "show", f"{selection.base}:{path}")
        except GitError:
            before = None
        try:
            after: str | None = (config.root / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            after = None
        return before, after

    selection.full_suite_reasons.extend(language.full_suite_reasons(changes, contents))
    selected = {test.path: list(test.reasons) for test in selection.tests}
    if changes or selection.tests:
        for nodeid in config.always_run:
            selected.setdefault(nodeid, []).append("always run (configured)")
    # Test code the map answered line by line needs no rule widening it to files.
    unanswered = [change for change in changes if change.path not in precise_test_code]
    scopes = language.scopes(unanswered)

    def read_before(path: str) -> str | None:
        if selection.map_commit is None:
            return None
        try:
            return run_git(config.root, "show", f"{selection.map_commit}:{path}")
        except GitError:
            return None

    importers, helper_scopes = analysis.helper_dependents(unanswered, line_changes, read_before)
    for importer, reason in importers.items():
        selected.setdefault(importer, []).append(reason)
    for directory, why in helper_scopes.items():
        scopes.setdefault(directory, why)
    for test_file in language.test_files(config.root, config.test_paths):
        path = str(test_file)
        for directory, why in sorted(scopes.items()):
            if is_in_scope(path, directory):
                kept = [n for n in selected if n.split("::", 1)[0] == path and n != path]
                reasons = [r for n in kept for r in selected.pop(n)]
                selected.setdefault(path, []).extend([*reasons, f"{why} changed"])
    selection.tests = [
        SelectedTest(path=nodeid, reasons=tuple(dict.fromkeys(why)))
        for nodeid, why in sorted(selected.items())
    ]


def _open_usable_map(config: Config) -> CoverageMap | None:
    if not (config.store_path / MAP_FILENAME).is_file():
        return None
    store = CoverageMap.open(config)
    if map_status(store, config.root).usable:
        return store
    store.close()
    return None


def _changes_since_map(
    root: Path, base: str, map_commit: str, changes: list[ChangedFile]
) -> tuple[list[ChangedFile], list[FileLineChanges]]:
    """Changed files and lines, with line numbers in the map's numbering.

    The diff from the map's commit to the working tree gives lines in the
    numbering the map recorded.

    - When the map is as old as ``base`` or older, only the files changed since
      ``base`` matter; their lines come from the diff since the map, which
      may include a few earlier edits to the same file (a safe superset).
    - When ``base`` is older than the map, the changes between ``base`` and
      the map's commit matter too. They are already part of the map's version
      of each file, so their *new* line numbers are the ones to look up.
    """
    since_map = changed_lines(root, map_commit)
    if not _is_strict_ancestor(root, base, map_commit):
        wanted = {change.path for change in changes} | {
            change.old_path for change in changes if change.old_path
        }
        line_changes = [
            change for change in since_map if change.old_path in wanted or change.new_path in wanted
        ]
        return changes, line_changes

    line_changes = list(since_map)
    files = {change.path: change for change in changes}
    for change in working_tree_changes(root, map_commit):
        files.setdefault(change.path, change)
    for earlier in changed_lines(root, base, map_commit):
        if earlier.new_path is None:
            line_changes.append(earlier)
            continue
        line_changes.append(
            FileLineChanges(
                old_path=earlier.new_path,
                new_path=earlier.new_path,
                old_lines=set(earlier.new_lines),
                new_lines=set(earlier.new_lines),
            )
        )
    return sorted(files.values(), key=lambda c: c.path), line_changes


def _is_strict_ancestor(root: Path, older: str, newer: str) -> bool:
    try:
        older_sha = run_git(root, "rev-parse", older).strip()
        newer_sha = run_git(root, "rev-parse", newer).strip()
        if older_sha == newer_sha:
            return False
        run_git(root, "merge-base", "--is-ancestor", older_sha, newer_sha)
    except GitError:
        return False
    return True


def _test_code_answered(
    store: CoverageMap,
    line_changes: list[FileLineChanges],
    coverage: SelectorResult,
    analysis: Analysis,
) -> set[str]:
    """Changed test code (tests, fixtures, helpers, conftest.py) the map answers line by line.

    That takes a map of the whole suite that measured the file, no change to
    code that runs when the file loads (the map reports those as fallbacks),
    and no new line outside a function body, which would also run on load.
    """
    if not store.complete:
        return set()
    config = analysis.config
    answered: set[str] = set()
    for change in line_changes:
        if change.old_path is None or change.new_path is None:
            continue
        if not _is_test_code(change.new_path, analysis):
            continue
        if change.old_path in coverage.fallback_files or not store.has_file(change.old_path):
            continue
        try:
            source = (config.root / change.new_path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        bodies = analysis.function_body_lines(source)
        if bodies is None or set(change.new_lines) - bodies:
            continue
        answered.add(change.new_path)
    return answered


def _is_test_code(path: str, analysis: Analysis) -> bool:
    """A test file, or a file under the test paths that is no project module."""
    file = PurePosixPath(path)
    if analysis.language.is_test_file(file):
        return True
    config = analysis.config
    under = any(file.is_relative_to(d) for d in config.test_paths if d not in ("", "."))
    return under and analysis.language.module_for_path(path, config) is None


def _narrow_changed_test_files(
    static: SelectorResult,
    line_changes: list[FileLineChanges],
    analysis: Analysis,
    since: str,
    answered: Collection[str] = (),
) -> None:
    """Run only the tests an edit reaches, in a test file selected just for being edited.

    ``since`` is the commit the old line numbers count from: the map's, not the base.
    For a file in ``answered``, the map has already selected the tests that ran
    the changed code outside the tests, so only the tests holding changed lines
    are added here.
    """
    root = analysis.config.root
    by_file = {c.new_path: c for c in line_changes if c.new_path and c.old_path}
    for nodeid, reasons in list(static.tests.items()):
        if reasons != ["test file changed"] or nodeid not in by_file:
            continue
        change = by_file[nodeid]
        try:
            source = (root / nodeid).read_text(encoding="utf-8")
        except OSError:
            continue
        try:
            old_source: str | None = run_git(root, "show", f"{since}:{change.old_path}")
        except GitError:
            old_source = None
        if nodeid in answered and old_source is not None:
            current = set(analysis.tests_holding(nodeid, source, _every_line(source)))
            narrowed: list[str] | None = [
                *analysis.tests_holding(nodeid, source, set(change.new_lines)),
                *(
                    test
                    for test in analysis.tests_holding(nodeid, old_source, set(change.old_lines))
                    if test in current
                ),
            ]
        else:
            before = (old_source, set(change.old_lines)) if old_source is not None else None
            narrowed = analysis.tests_reached(nodeid, source, set(change.new_lines), before)
        if narrowed is None:
            continue
        del static.tests[nodeid]
        for test in dict.fromkeys(narrowed):
            static.add(test, "test changed")


def _drop_deleted_tests(selection: EngineSelection, config: Config) -> None:
    """Leave out tests the change deleted: asking pytest for them would fail the run.

    The map can still name a deleted test, because it ran the changed lines
    before. A test whose file is gone, or whose name was in its file at the
    map's commit and is not any more, was deleted.
    """
    if selection.map_commit is None:
        return
    current: dict[str, str | None] = {}
    before: dict[str, str | None] = {}
    kept = []
    for test in selection.tests:
        file, _, rest = test.path.partition("::")
        if not rest:
            kept.append(test)
            continue
        if file not in current:
            try:
                current[file] = (config.root / file).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                current[file] = None
        name = rest.split("::", 1)[0].split("[", 1)[0]
        source = current[file]
        if source is not None and name in source:
            kept.append(test)
            continue
        if file not in before:
            try:
                before[file] = run_git(config.root, "show", f"{selection.map_commit}:{file}")
            except GitError:
                before[file] = None
        old = before[file]
        deleted = old is not None and name in old and (source is None or name not in source)
        if not deleted:
            kept.append(test)
    selection.tests = kept


def _every_line(source: str) -> set[int]:
    return set(range(1, source.count("\n") + 2))


def _add_users_of_changed_test_modules(
    static: SelectorResult,
    store: CoverageMap,
    line_changes: list[FileLineChanges],
    coverage: SelectorResult,
    analysis: Analysis,
) -> None:
    """Tests elsewhere that use test code whose module-level code changed.

    A helper module or class in the test directories (``tests/__init__.py``,
    a mixin, a test file imported by another) affects every test that ran
    any of it when the code that runs on import changes. The map knows them,
    however the helper was imported.
    """
    for change in line_changes:
        path = change.old_path
        if path is None or path not in coverage.fallback_files:
            continue
        if not _is_test_code(path, analysis):
            continue
        try:
            old = run_git(analysis.config.root, "show", f"{store.commit or 'HEAD'}:{path}")
        except GitError:
            continue
        users = store.tests_covering(path, _every_line(old))
        for nodeid in users:
            if nodeid.split("::", 1)[0] != path:
                static.add(nodeid, f"uses {path}, whose module-level code changed")


def _add_tests_new_since_map(
    static: SelectorResult, store: CoverageMap, analysis: Analysis, since: str
) -> None:
    """Select tests the map has never seen, in test files changed since it was recorded.

    A test added after the map knows nothing of the code it runs, so any
    change may affect it. Tests added since the base are selected anyway, as
    their file changed; this catches those added between the map and the base.
    """
    if not store.complete:
        return
    root = analysis.config.root
    try:
        names = run_git(root, "diff", "--name-only", "--no-renames", since).splitlines()
    except GitError:
        return
    known = {nodeid.split("[", 1)[0] for nodeid in store.test_ids()}
    for name in names:
        file = PurePosixPath(name)
        if not analysis.language.is_test_file(file) or name in static.tests:
            continue
        try:
            source = (root / file).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for test in analysis.language.tests_in_file(source):
            nodeid = f"{name}::{test}"
            if nodeid not in known:
                static.add(nodeid, "added since the coverage map was recorded")


def _explain_fallbacks(
    static: SelectorResult, fallback_files: dict[str, str], config: Config, language: Language
) -> None:
    """Say why a file was handled at file level instead of line level."""
    why_by_module: dict[str, str] = {}
    for path, why in fallback_files.items():
        module = language.module_for_path(path, config)
        if module is not None:
            why_by_module[module] = why
    for reasons in static.tests.values():
        for index, reason in enumerate(reasons):
            module = reason.removeprefix("depends on ")
            if reason.startswith("depends on ") and module in why_by_module:
                reasons[index] = f"{reason} (file level: {why_by_module[module]})"


def _merge(
    selection: EngineSelection, static: SelectorResult, coverage: SelectorResult | None
) -> None:
    """Union of both strategies; a whole test file absorbs its individual tests."""
    reasons: dict[str, list[str]] = {}
    whole_files = set(static.tests)
    if coverage is not None:
        for nodeid, why in coverage.tests.items():
            file = nodeid.split("::", 1)[0]
            target = file if file in whole_files else nodeid
            reasons.setdefault(target, []).extend(why)
    for nodeid, why in static.tests.items():
        reasons.setdefault(nodeid, []).extend(why)
    selection.tests = [
        SelectedTest(path=nodeid, reasons=tuple(dict.fromkeys(why)))
        for nodeid, why in sorted(reasons.items())
    ]
    unexplained = [test.path for test in selection.tests if not test.reasons]
    if unexplained:  # pragma: no cover - every strategy gives reasons
        raise AssertionError(f"tests selected without a reason: {unexplained}")
    selection.unmapped_files = sorted(set(static.unmapped_files))
    selection.full_suite_reasons = list(static.full_suite_reasons)
