"""Combine the selection strategies into one answer: which tests to run."""

from __future__ import annotations

import contextlib
import inspect
import re
import sqlite3
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath

from impacta import touches
from impacta.baseline import Manifest, decode, diff_many, find_renames, line_changes
from impacta.baseline import changed_files as manifest_changes
from impacta.budget import apply_budget
from impacta.config import Config, ConfigError
from impacta.discovery import walks_kept
from impacta.environment import check as check_environment
from impacta.environment import project_name
from impacta.git import (
    ChangedFile,
    FileLineChanges,
    GitError,
    changed_lines,
    check_ref,
    file_at,
    run_git,
    working_tree_changes,
)
from impacta.installed import compare
from impacta.languages import Analysis, Language, language_for
from impacta.llm.client import LLMClient
from impacta.llm.usage import Prices
from impacta.noncode import runtime_changes
from impacta.ordering import order_tests
from impacta.references import find_references, mentions, reference_names
from impacta.results import TestResult
from impacta.rules import is_in_scope, tool_settings_changed
from impacta.select import SelectedTest
from impacta.selectors import (
    CoverageSelector,
    SelectionContext,
    SelectorResult,
    StaticSelector,
)
from impacta.store import CoverageMap


@dataclass
class EngineSelection:
    """The tests to run for a change, and how they were chosen."""

    tests: list[SelectedTest] = field(default_factory=list)
    strategy: str = "static"
    base: str | None = None  # None: every change since the coverage map last saw the project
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
    # Files edited since the project was installed without -e: tests run the old code.
    outdated_copies: list[str] = field(default_factory=list)
    flaky_tests: list[str] = field(default_factory=list)
    dropped_by_budget: list[str] = field(default_factory=list)
    estimated_seconds: float | None = None
    # The project's files as selection saw them (with a map), for recording the run.
    manifest: Manifest | None = field(default=None, repr=False, compare=False)

    @property
    def nodeids(self) -> list[str]:
        return [test.path for test in self.tests]

    @property
    def since(self) -> str:
        """What the changes are counted from, for people to read."""
        if self.base is not None:
            return self.base
        return "the last recorded run" if self.strategy != "static" else "HEAD"

    @property
    def needs_full_suite(self) -> bool:
        return bool(self.full_suite_reasons)

    @property
    def without_map(self) -> bool:
        """Whether no usable coverage map took part in the selection."""
        return self.strategy == "static"

    @property
    def warning(self) -> str:
        """What keeps the selected tests from testing the change, if anything."""
        if self.without_map and not self.needs_full_suite:
            return (
                "there is no usable coverage map, so only imports were followed and tests can be "
                "missing. `impacta run` runs everything once and builds it"
            )
        if not self.outdated_copies:
            return ""
        from impacta.recording import outdated_copy  # recording imports this module

        return outdated_copy(self.outdated_copies)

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
            "outdated_copies": self.outdated_copies,
            "warning": self.warning,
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
    base: str | None = None,
    *,
    use_map: bool = True,
    budget_seconds: float | None = None,
    llm: LLMClient | None = None,
    llm_prices: Prices | None = None,
    llm_note: str | None = None,
    runner: str | None = None,
) -> EngineSelection:
    """Select the tests affected by changes, and say why each one was chosen.

    See ``_select``; the project's folders are walked once for the whole selection.
    ``runner`` is the interpreter that will run the tests; when None, the one
    the map was recorded with is assumed.
    """
    if budget_seconds is not None and not budget_seconds >= 0:  # nor not-a-number
        raise ConfigError(f"the time budget must be zero seconds or more, not {budget_seconds:g}")
    with walks_kept():
        return _select(
            config,
            base,
            use_map=use_map,
            budget_seconds=budget_seconds,
            llm=llm,
            llm_prices=llm_prices,
            llm_note=llm_note,
            runner=runner,
        )


def _select(
    config: Config,
    base: str | None = None,
    *,
    use_map: bool = True,
    budget_seconds: float | None = None,
    llm: LLMClient | None = None,
    llm_prices: Prices | None = None,
    llm_note: str | None = None,
    runner: str | None = None,
) -> EngineSelection:
    """Select the tests affected by changes, and say why each one was chosen.

    With a usable coverage map, the changes are every difference between the
    project as the map last saw it and the files on disk, committed or not;
    ``base`` (a git ref) narrows them to the files changed since that ref.
    Changed lines select individual tests, and the import graph covers what
    the map cannot answer for (new files, import-time code, files the map
    does not know). Without a map, the changes since ``base`` (HEAD when
    None) decide alone, at file level, through the import graph.
    """
    root = config.root
    language = language_for(config)
    analysis = language.analyze(config)
    if base is not None:
        check_ref(base)
    selection = EngineSelection(base=base)
    line_changes: list[FileLineChanges] = []
    precise_test_code: set[str] = set()
    changes: list[ChangedFile] = []

    store = _open_usable_map(config) if use_map else None
    try:
        if store is None:
            try:
                changed = working_tree_changes(root, base or "HEAD")
                changes = _drop_ignored(changed, config, selection)
            except GitError:
                selection.full_suite_reasons = [
                    "no coverage map yet, and no git history to compare with"
                ]
                return _finish(selection, config, base, budget_seconds, llm, llm_prices, llm_note)
            static = StaticSelector().select(
                SelectionContext(config=config, changes=changes, analysis=analysis)
            )
            _merge(selection, static, coverage=None)
            read_before = _git_reader(root, base or "HEAD")
        else:
            selection.strategy = "coverage+static"
            selection.map_commit = store.commit
            current = store.scan(root)
            selection.manifest = current
            since_map = manifest_changes(store.manifest(), current)
            since_map = _drop_ignored(since_map, config, selection)
            read_before = store.baseline_text
            changes, line_changes = _changes(store, current, since_map, base, root)
            changes = _drop_ignored(changes, config, selection)
            line_changes = [
                c
                for c in line_changes
                if not is_ignored(c.new_path or c.old_path or "", config.ignore)
            ]
            released = analysis.trace_releases(store, line_changes)
            context = SelectionContext(
                config=config,
                changes=changes,
                analysis=analysis,
                line_changes=line_changes,
                store=store,
            )
            coverage = CoverageSelector().select(context)
            traced = analysis.trace_fallbacks(
                store, line_changes, coverage.fallback_files, coverage.signatures
            )
            written = analysis.trace_state_writes(store, line_changes)
            for found_so in (traced, written, released):
                for nodeid, reasons in found_so.items():
                    for reason in reasons:
                        coverage.add(nodeid, reason)
            in_diff = {c.old_path for c in line_changes} | {c.new_path for c in line_changes}
            needs_static = [
                change
                for change in changes
                if change.path in coverage.fallback_files
                or change.path not in in_diff
                # A move leaves the old path empty: whoever loaded it by that path fails.
                or change.status == "renamed"
                # A changed test file can hold new tests, which no map knows.
                or language.is_test_file(PurePosixPath(change.path))
            ]
            context.changes = needs_static
            static = StaticSelector().select(context)
            selection.fallback_files = dict(coverage.fallback_files)
            selection.never_imported = list(coverage.never_imported)
            _explain_fallbacks(static, coverage.fallback_files, config, language)
            precise_test_code = _test_code_answered(store, line_changes, coverage, analysis)
            _narrow_changed_test_files(
                static, line_changes, analysis, read_before, precise_test_code
            )
            _add_tests_new_since_map(static, store, analysis, [c.path for c in since_map])
            _add_users_of_changed_test_modules(
                static, store, line_changes, coverage, analysis, read_before
            )
            # Tests the tracer found by name, too: they may sit in a file the suite leaves out.
            for found in (static, coverage):
                _drop_uncollected_test_files(found, store, analysis, since_map, read_before)
            _merge(selection, static, coverage=coverage)
            _check_environment(selection, store, config, runner)
            _check_installed_code(selection, store, current)
        selection.changed_files = sorted({change.path for change in changes})
        selection.non_code_changes = runtime_changes(
            [path for path in selection.unmapped_files if not language.is_rule_file(path)],
            config.test_paths,
        )
        _trace_references(
            selection, analysis, {c.path for c in changes if c.status in ("added", "renamed")}
        )
        if store is not None:
            # Only comments or blank lines changed: nothing that runs.
            unaltered = {
                c.new_path for c in line_changes if c.new_path and not c.old_lines | c.new_lines
            }
            seen = _trace_touches(selection, store, changes, unaltered, analysis)
            _trace_kept_values(selection, store, line_changes, seen, read_before, analysis)
        read_base = read_before if store is None or base is None else _git_reader(root, base)
        # Declared dependencies count once installed, if each run compares installs.
        installs_checked = (
            config.check_environment and store is not None and store.environment() is not None
        )
        _apply_rules(
            selection,
            changes,
            line_changes,
            analysis,
            read_base,
            read_before,
            precise_test_code,
            installs_checked=installs_checked,
        )
        if store is not None:
            _add_pending(selection, store.pending())
        _drop_deleted_tests(selection, config, read_before if store is not None else None)
        if store is not None:
            _widen_to_new_cases(selection, store)
            _add_loaders(selection, store, line_changes, analysis, read_before)
    finally:
        if store is not None:
            store.close()
        analysis.save()
    return _finish(selection, config, base, budget_seconds, llm, llm_prices, llm_note)


def _finish(
    selection: EngineSelection,
    config: Config,
    base: str | None,
    budget_seconds: float | None,
    llm: LLMClient | None,
    llm_prices: Prices | None,
    llm_note: str | None,
) -> EngineSelection:
    if selection.untraced_changes and not selection.needs_full_suite:
        if llm is not None:
            _ask_model(selection, config, base, llm, llm_prices)
        elif llm_note:
            selection.llm = {"skipped": llm_note}
    if not selection.needs_full_suite:
        _add_coupled(selection, config)
    # A test whose file is selected whole runs anyway: one entry, every reason.
    selection.tests = [
        SelectedTest(path=nodeid, reasons=tuple(dict.fromkeys(why)))
        for nodeid, why in sorted(
            _fold_into_wider({t.path: list(t.reasons) for t in selection.tests}).items()
        )
    ]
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


def _add_coupled(selection: EngineSelection, config: Config) -> None:
    """Run both tests of a pair whose outcome depends on their order (see ``impacta.order``)."""
    if not config.map_path.is_file():
        return
    with CoverageMap.open(config) as store:
        pairs = store.couplings()
    if not pairs:
        return
    from impacta.recording import covers  # recording imports this module

    chosen = {test.path for test in selection.tests}

    def is_chosen(nodeid: str) -> bool:
        return any(covers(path, nodeid) for path in chosen)

    added: dict[str, str] = {}
    for first, second in pairs:
        if is_chosen(first) and not is_chosen(second):
            added.setdefault(second, f"depends on {first}, which runs before it")
        elif is_chosen(second) and not is_chosen(first):
            added.setdefault(first, f"{second} depends on it running first")
    selection.tests = sorted(
        [*selection.tests, *(SelectedTest(path=n, reasons=(why,)) for n, why in added.items())],
        key=lambda test: test.path,
    )


Reader = Callable[[str], str | None]


def _git_reader(root: Path, ref: str | None) -> Reader:
    def read(path: str) -> str | None:
        if ref is None:
            return None
        try:
            return run_git(root, "show", f"{check_ref(ref)}:{path}")
        except GitError:
            return None

    return read


def _changes(
    store: CoverageMap,
    current: Manifest,
    since_map: list[ChangedFile],
    base: str | None,
    root: Path,
) -> tuple[list[ChangedFile], list[FileLineChanges]]:
    """Changed files and lines, with line numbers in the map's numbering."""
    old = store.manifest()
    renames = find_renames(old, current, store.baseline_text, lambda p: _read_text(root, p))
    moved = set(renames.values())
    since_map = [
        ChangedFile(c.path, "renamed", renames[c.path]) if c.path in renames else c
        for c in since_map
        if c.path not in moved
    ]
    every = _all_line_changes(store, root, old, current, since_map)
    if base is None:
        return since_map, every
    changes = working_tree_changes(root, base)  # a bad ref is the caller's to report
    # Git knows nothing of the files it ignores: those changed since the map count.
    apart = set(store.extra_files()) - {change.path for change in changes}
    changes += [change for change in since_map if change.path in apart]
    return _narrow_to_base(store, root, base, changes, every)


def _all_line_changes(
    store: CoverageMap, root: Path, old: Manifest, new: Manifest, changes: list[ChangedFile]
) -> list[FileLineChanges]:
    """The changed lines of every changed file, from one diff of them all."""
    sides = []
    for change in changes:
        source = change.old_path or change.path
        before, after = old.get(source), new.get(change.path)
        old_text = store.baseline_text(source) if before is not None else None
        new_text = _read_text(root, change.path) if after is not None else None
        sides.append((change, source, before, after, old_text, new_text))
    both = [i for i, side in enumerate(sides) if side[4] is not None and side[5] is not None]
    diffs = diff_many([(sides[i][4] or "", sides[i][5] or "") for i in both])
    opcodes = dict(zip(both, diffs, strict=True))
    return [
        line_changes(
            change.path,
            old_text,
            new_text,
            old_size=before.size if before is not None else None,
            new_size=after.size if after is not None else None,
            old_path=source,
            opcodes=opcodes.get(index),
        )
        for index, (change, source, before, after, old_text, new_text) in enumerate(sides)
    ]


def _read_text(root: Path, path: str) -> str | None:
    try:
        return decode((root / path).read_bytes())
    except OSError:
        return None


def _narrow_to_base(
    store: CoverageMap,
    root: Path,
    base: str,
    changes: list[ChangedFile],
    since_map: list[FileLineChanges],
) -> tuple[list[ChangedFile], list[FileLineChanges]]:
    """The changes since ``base``, with lines from the diff since the map.

    - When the map is as old as ``base`` or older, only the files changed
      since ``base`` matter; their lines come from the diff since the map,
      which may include a few earlier edits to the same file (a safe superset).
    - When ``base`` is older than the map, the changes between ``base`` and
      the map matter too. They are already part of the map's version of each
      file, so their *new* line numbers are the ones to look up. That needs
      the map to hold exactly a commit, with no local changes.
    """
    map_commit = store.commit
    clean = store.get_meta("dirty") == "0"
    if map_commit is None or not clean or not _is_strict_ancestor(root, base, map_commit):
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
                old_lines=earlier.new_lines | _reached_since(root, base, earlier, store),
                new_lines=set(earlier.new_lines),
            )
        )
    return sorted(files.values(), key=lambda c: c.path), line_changes


def _reached_since(root: Path, base: str, change: FileLineChanges, store: CoverageMap) -> set[int]:
    """The lines, as the map has them, that ran for the tests getting to a change since ``base``.

    A line that was taken out is in no version the map knows: seen backwards,
    from the map to ``base``, it is a line put in.
    """
    path = change.new_path
    if path is None or change.old_path is None or not path.endswith((".py", ".pyi")):
        return set()
    now, before = store.baseline_text(path), file_at(root, base, change.old_path)
    if now is None or before is None:
        return set()
    now = now.replace("\r\n", "\n")
    return line_changes(
        path, now, before.replace("\r\n", "\n"), old_size=len(now), new_size=len(before)
    ).old_lines


def _check_environment(
    selection: EngineSelection, store: CoverageMap, config: Config, runner: str | None
) -> None:
    """Run everything when the interpreter or a package changed since the map was recorded."""
    if not config.check_environment:
        return
    recorded = store.environment()
    if recorded is None:
        return
    differences, fresher = check_environment(recorded, project_name(config.root), runner)
    if fresher is not None:
        with contextlib.suppress(sqlite3.Error):  # a read-only map: ask again next time
            store.set_environment(fresher)
    if not differences:
        return
    shown = "; ".join(differences[:3])
    more = f" (and {len(differences) - 3} more)" if len(differences) > 3 else ""
    selection.full_suite_reasons.append(f"the test environment changed: {shown}{more}")


def _check_installed_code(
    selection: EngineSelection, store: CoverageMap, current: Manifest
) -> None:
    """Compare the installed copy the tests run, if they run one, with the project."""
    recorded = store.installed_code()
    if recorded is None:
        return
    old = {path: state.sha for path, state in store.manifest().items()}
    new = {path: state.sha for path, state in current.items()}
    unknown, selection.outdated_copies = compare(recorded, old, new)
    if unknown:
        shown = ", ".join(unknown[:3]) + (f" and {len(unknown) - 3} more" if unknown[3:] else "")
        selection.full_suite_reasons.append(
            f"the installed copy of the project is not the one the map was made with: {shown}"
        )


def _add_pending(selection: EngineSelection, pending: dict[str, str]) -> None:
    """Tests owed a run: affected by an earlier change, or failing, and not passed since."""
    if not pending:
        return
    selected = {test.path: list(test.reasons) for test in selection.tests}
    files = {nodeid for nodeid in selected if "::" not in nodeid}
    for nodeid, reason in pending.items():
        if nodeid.split("::", 1)[0] in files and nodeid not in selected:
            selected[nodeid.split("::", 1)[0]].append(reason)
            continue
        selected.setdefault(nodeid, []).append(reason)
    selection.tests = [
        SelectedTest(path=nodeid, reasons=tuple(dict.fromkeys(why)))
        for nodeid, why in sorted(selected.items())
    ]


def _history(config: Config) -> tuple[dict[str, TestResult], set[str]]:
    if not config.map_path.is_file():
        return {}, set()
    with CoverageMap.open(config) as store:
        return store.test_results(), store.flaky_tests()


def _trace_references(
    selection: EngineSelection, analysis: Analysis, added: set[str] | None = None
) -> None:
    """Add the tests that reach code naming a changed data file, template or fixture.

    ``added`` are the files new at their path, which may be new cases of a test.
    """
    if not selection.non_code_changes:
        return
    config = analysis.config
    language = analysis.language
    searched = language.source_files(config.root, (*config.source_paths, *config.test_paths))
    # Who read these is known: only code that says the file's name may be one more.
    seen = _seen_read(config, set(selection.non_code_changes) - (added or set()))
    selection.references = find_references(
        config.root, selection.non_code_changes, searched, config.test_paths, seen
    )
    selected = {test.path: list(test.reasons) for test in selection.tests}
    test_files = {str(path) for path in language.test_files(config.root, config.test_paths)}
    for changed, files in selection.references.items():
        # A Python file is imported, and followed through the imports instead.
        if files or changed in seen or changed.endswith(".py"):
            continue
        if _under_any(changed, config.test_paths):
            files.extend(_nearest_tests(changed, test_files))
    known = _known_tests(config)
    for changed, files in selection.references.items():
        if _under_any(changed, config.test_paths) and any(file in test_files for file in files):
            # Test data the tests themselves name: they are the ones that read it.
            files = [file for file in files if file in test_files]
        for file in files:
            if file in test_files:
                cases = _tests_for_data_file(
                    file, changed, known.get(file, []), new=changed in (added or set())
                )
                for nodeid in cases:
                    selected.setdefault(nodeid, []).append(f"reads {changed}")
                continue
            module = language.module_for_path(file, config)
            if module is None:
                continue
            reaching = _tests_reaching(file, changed, analysis)
            if reaching is not None:
                for nodeid, why in reaching.items():
                    selected.setdefault(nodeid, []).append(why)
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
        for nodeid, why in sorted(_fold_into_wider(selected).items())
    ]


def _seen_read(config: Config, paths: Collection[str]) -> set[str]:
    """Those of ``paths`` that some test was seen reading: the map knows which ones did."""
    if not paths or not config.map_path.is_file():
        return set()
    with CoverageMap.open(config) as store:
        return set(paths).intersection(store.files_read())


def _folders_of(manifest: Manifest) -> set[str]:
    folders = {"."}
    for path in manifest:
        folder = path.rpartition("/")[0]
        while folder and folder not in folders:
            folders.add(folder)
            folder = folder.rpartition("/")[0]
    return folders


@dataclass
class _Seen:
    """The tests seen using something changed while they ran."""

    readers: set[str]  # they read a file, looked for it or listed its folder
    finders: set[str]  # those for whom a file came or went, not only its content
    starters: set[str]  # they ran a program that may have


def _trace_touches(
    selection: EngineSelection,
    store: CoverageMap,
    changes: Sequence[ChangedFile],
    unaltered: Collection[str],
    analysis: Analysis,
) -> _Seen:
    """Add the tests seen reading a changed file, or listing a folder that gained or lost one.

    This is what the tests did, recorded while they ran: a path built at run
    time, a folder walked for cases, a file a fixture loads. What a module did
    on import counts for every test that uses the module.
    """
    config = analysis.config
    touched: dict[str, set[str]] = {kind: set() for kind in touches.KINDS}
    old = _folders_of(store.manifest())
    new = _folders_of(selection.manifest or {})
    for change in changes:
        for path in {change.path, change.old_path or change.path}:
            touched[touches.READ].add(path)
            if PurePosixPath(path).name == touches.PYPROJECT and tool_settings_changed(
                store.baseline_text(path), _read_text(config.root, path)
            ):
                touched[touches.READ].add(path + touches.TOOL_TABLES)
            parents = [str(folder) for folder in PurePosixPath(path).parents]
            touched[touches.TREE].update(parents)
            if change.status not in ("added", "deleted", "renamed"):
                continue
            touched[touches.SEEN].add(path)
            for folder in parents:
                touched[touches.LIST].add(folder)
                if folder in old and folder in new:
                    break
                touched[touches.SEEN].add(folder)  # it came, or went, with the file
        if (
            change.path.endswith(".py")
            and not analysis.language.is_test_file(PurePosixPath(change.path))
            and not (change.status == "modified" and change.path in unaltered)
        ):
            touched[touches.CODE].add(".")
    selected = {test.path: list(test.reasons) for test in selection.tests}
    for change in changes:
        # A text file pytest collects tests from (--doctest-glob="*.md").
        if change.status == "modified" and not change.path.endswith(".py"):
            for nodeid in store.tests_in_file(change.path):
                selected.setdefault(nodeid, []).append("test file changed")
    seen = store.tests_touching(touched)
    for nodeid, reasons in seen.items():
        selected.setdefault(nodeid, []).extend(reasons)
    for module, paths in store.modules_touching(touched).items():
        file = PurePosixPath(module)
        name = analysis.language.module_for_path(module, config)
        if name is None or analysis.language.is_test_file(file) or file.name == "conftest.py":
            continue  # collected with its tests, which got what it touched
        static = StaticSelector().select(
            SelectionContext(
                config=config, changes=[ChangedFile(module, "modified")], analysis=analysis
            )
        )
        shown = ", ".join(sorted(paths))
        for nodeid in static.tests:
            selected.setdefault(nodeid, []).append(f"uses {name}, which reads {shown} on import")
    selection.tests = [
        SelectedTest(path=nodeid, reasons=tuple(dict.fromkeys(why)))
        for nodeid, why in sorted(_fold_into_wider(selected).items())
    ]
    programs = {kind: touched.pop(kind) for kind in (touches.TREE, touches.CODE)}
    readers = set(store.tests_touching(touched))
    touched[touches.READ] &= touched[touches.SEEN]
    return _Seen(readers, set(store.tests_touching(touched)), set(store.tests_touching(programs)))


def _trace_kept_values(
    selection: EngineSelection,
    store: CoverageMap,
    line_changes: Sequence[FileLineChanges],
    seen: _Seen,
    read_before: Reader,
    analysis: Analysis,
) -> None:
    """Add the tests given a value that changed code made, and a cache kept, for another."""
    lines: dict[str, set[int]] = {}
    for change in line_changes:
        source = read_before(change.old_path) if change.old_path and change.old_lines else None
        if change.old_path is None or source is None:
            continue
        lines[change.old_path] = change.old_lines - analysis.language.docstring_lines(source)
    selected = {test.path: list(test.reasons) for test in selection.tests}
    traced = analysis.trace_kept_values(
        store, lines, seen.readers, seen.starters, selected, seen.finders
    )
    if not traced:
        return
    for nodeid, reason in traced.items():
        selected.setdefault(nodeid, []).append(reason)
    selection.tests = [
        SelectedTest(path=nodeid, reasons=tuple(dict.fromkeys(why)))
        for nodeid, why in sorted(_fold_into_wider(selected).items())
    ]


def _tests_reaching(file: str, changed: str, analysis: Analysis) -> dict[str, str] | None:
    """The tests that got to the lines of ``file`` naming ``changed``, with why.

    Inside a function, those that ran one of the lines. A name at module level (a
    constant, a class attribute, a default argument) is followed to what reads it.
    None when the map cannot tell, which sends the caller to every test using the
    module.
    """
    config = analysis.config
    if not config.map_path.is_file():
        return None
    names = reference_names(changed, config.test_paths)
    with CoverageMap.open(config) as store:
        text = store.baseline_text(file)  # numbered as the map knows the file
        if text is None:
            return None
        lines = {
            number
            for number, line in enumerate(text.splitlines(), start=1)
            if any(mentions(line, name) for name in names)
        }
        if not lines:
            return None  # the file named it only since the map: no lines to ask about
        bodies = analysis.function_body_lines(text)
        if bodies is None:
            return None
        why = f"runs the lines of {file} that name {changed}"
        found = dict.fromkeys(sorted(store.tests_covering(file, lines & bodies)), why)
        if lines - bodies:
            reading = analysis.tests_reading_lines(store, file, lines - bodies, names)
            if reading is None:
                return None
            why = f"reads what names {changed} in {file}"
            found = {**dict.fromkeys(reading, why), **found}
        return found


def _fold_into_wider(selected: dict[str, list[str]]) -> dict[str, list[str]]:
    """Fold a test into its file, or a case into its test, when that is selected too."""
    folded: dict[str, list[str]] = {}
    for nodeid in sorted(selected, key=len):
        file = nodeid.split("::", 1)[0]
        function = nodeid.split("[", 1)[0]
        wider = next((w for w in (file, function) if w != nodeid and w in folded), None)
        folded.setdefault(wider or nodeid, []).extend(selected[nodeid])
    return folded


def _nearest_tests(changed: str, test_files: set[str]) -> list[str]:
    """Test files beside test data nothing names: in its folder, or the nearest one above.

    Tests usually find their data relative to themselves
    (``Path(__file__).parent / "cases"``), with a name too plain to look for.
    """
    folders = [PurePosixPath(file).parent for file in test_files]
    for folder in PurePosixPath(changed).parents:
        beside = sorted(
            f for f, parent in zip(test_files, folders, strict=True) if parent == folder
        )
        if beside:
            return beside
    return []


def _under_any(path: str, directories: tuple[str, ...]) -> bool:
    return any(
        directory not in ("", ".") and PurePosixPath(path).is_relative_to(directory)
        for directory in directories
    )


def _known_tests(config: Config) -> dict[str, list[str]]:
    """The tests the map knows, by test file."""
    if not config.map_path.is_file():
        return {}
    by_file: dict[str, list[str]] = {}
    with CoverageMap.open(config) as store:
        for nodeid in store.test_ids():
            by_file.setdefault(nodeid.split("::", 1)[0], []).append(nodeid)
    return by_file


def _tests_for_data_file(
    test_file: str, changed: str, known: list[str], *, new: bool = False
) -> list[str]:
    """The tests of ``test_file`` that can read ``changed``.

    A test parametrized over data files usually names each case after its file
    (pylint's ``test_functional[match_class_pattern]`` reads
    ``match_class_pattern.py`` and ``.txt``). Of a test with such a case, only
    that case runs; every other test of the file runs whole, as does the file
    when the map knows none of its tests.
    """
    stem = PurePosixPath(changed).stem
    if not known or len(stem) < 3:
        return [test_file]
    by_function: dict[str, list[str]] = {}
    for nodeid in known:
        by_function.setdefault(nodeid.split("[", 1)[0], []).append(nodeid)
    chosen: list[str] = []
    for function, ids in by_function.items():
        cases = [nodeid for nodeid in ids if stem in touches.case_names(nodeid)]
        if new and not cases and any("[" in nodeid for nodeid in ids):
            # A new case, most likely (the data file was added): the run looks for it
            # by name, and takes the whole function if it finds none (see
            # cases_found).
            cases = [f"{function}[{stem}]"]
        chosen.extend(cases if cases else [function])
    return chosen


def _ask_model(
    selection: EngineSelection,
    config: Config,
    base: str | None,
    llm: LLMClient,
    prices: Prices | None = None,
) -> None:
    """Let a model add tests for changes nothing else could trace. It cannot remove any."""
    from impacta.llm.cache import CachedClient
    from impacta.llm.context import build_context
    from impacta.llm.decide import ask_for_tests
    from impacta.llm.usage import MeteredClient

    untraced = {path: selection.non_code_changes[path] for path in selection.untraced_changes}
    with CoverageMap.open(config) as store:
        context = build_context(
            config, untraced, selection.nodeids, base, read_before=store.baseline_text
        )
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


def _own_files(config: Config) -> Callable[[str], bool]:
    try:
        store = config.store_path.resolve().relative_to(config.root.resolve()).as_posix() + "/"
    except ValueError:
        store = None

    def own(path: str) -> bool:
        return (store is not None and path.startswith(store)) or (
            path.endswith((".pyc", ".pyo")) and "__pycache__/" in path
        )

    return own


def _drop_ignored(
    changes: list[ChangedFile], config: Config, selection: EngineSelection
) -> list[ChangedFile]:
    kept = []
    own = _own_files(config)
    for change in changes:
        if own(change.path):
            continue  # Impacta's own data and Python's bytecode caches never change behaviour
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
    read_base: Reader,
    read_before: Reader,
    precise_test_code: Collection[str] = (),
    *,
    installs_checked: bool = False,
) -> None:
    """Widen the selection for changes the strategies cannot trace, and add always-run tests.

    ``read_base`` gives a file as it was where the changes are counted from;
    ``read_before`` as the line numbers in ``line_changes`` count it.
    """
    config = analysis.config
    language = analysis.language

    def contents(path: str) -> tuple[str | None, str | None]:
        before = read_base(path)
        try:
            after: str | None = (config.root / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            after = None
        return before, after

    if "installs_checked" in inspect.signature(language.full_suite_reasons).parameters:
        reasons = language.full_suite_reasons(changes, contents, installs_checked=installs_checked)
    else:  # a language written before the keyword existed
        reasons = language.full_suite_reasons(changes, contents)
    selection.full_suite_reasons.extend(reasons)
    selected = {test.path: list(test.reasons) for test in selection.tests}
    if changes or selection.tests:
        for nodeid in config.always_run:
            selected.setdefault(nodeid, []).append("always run (configured)")
    # Test code the map answered line by line needs no rule widening it to files,
    # and an edit of comments or blank lines only changes nothing.
    unchanged = {
        c.old_path
        for c in line_changes
        if c.old_path == c.new_path and not c.old_lines and not c.new_lines
    }
    unanswered = [
        change
        for change in changes
        if change.path not in precise_test_code and change.path not in unchanged
    ]
    scopes = language.scopes(unanswered)

    importers, helper_scopes = analysis.helper_dependents(unanswered, line_changes, read_before)

    def skipped(path: str) -> bool:
        """Kept out by norecursedirs: named on the command line, pytest would collect it."""
        return runner_skips(path, config.skip_dirs, config.test_paths)

    for importer, reason in importers.items():
        if not skipped(importer):
            selected.setdefault(importer, []).append(reason)
    for directory, why in helper_scopes.items():
        scopes.setdefault(directory, why)
    for test_file in language.test_files(config.root, config.test_paths):
        path = str(test_file)
        if skipped(path):
            continue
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
    """The map, when it has tests and the project as it recorded it (see MapStatus.usable)."""
    if not config.map_path.is_file():
        return None
    store = CoverageMap.open(config)
    if not store.is_empty() and store.has_baseline:
        return store
    store.close()
    return None


def _is_strict_ancestor(root: Path, older: str, newer: str) -> bool:
    try:
        older_sha = run_git(root, "rev-parse", check_ref(older)).strip()
        newer_sha = run_git(root, "rev-parse", check_ref(newer)).strip()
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
    read_before: Reader,
    answered: Collection[str] = (),
) -> None:
    """Run only the tests an edit reaches, in a test file selected just for being edited.

    ``read_before`` gives the file as the map saw it, where the old line numbers count from.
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
        old_source = read_before(change.old_path or nodeid)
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


LOADS = "loads {}, whose import runs other code now"


def _add_loaders(
    selection: EngineSelection,
    store: CoverageMap,
    line_changes: list[FileLineChanges],
    analysis: Analysis,
    read_before: Reader,
) -> None:
    """One test that imports each file changed at import time, when none is selected.

    A changed name no test reads selects nothing, and neither does a new import
    nobody uses. Either can still stop the file from loading, and then every
    test importing it fails: running one of them is enough to know.
    """
    config, language = analysis.config, analysis.language
    passed: list[str] | None = None  # the cheapest first
    deleted = _DeletedTests(config.root, read_before)
    # In an edited test file, only a test it still defines is sure to run.
    defined: dict[str, Collection[str]] = {}
    for change in line_changes:
        if change.new_path and language.is_test_file(PurePosixPath(change.new_path)):
            text = _read_text(config.root, change.new_path) or ""
            defined[change.new_path] = analysis.tests_holding(
                change.new_path, text, _every_line(text)
            )

    def can_run(nodeid: str) -> bool:
        file, _, rest = nodeid.split("[", 1)[0].partition("::")
        known = not rest or file not in defined or f"{file}::{rest}" in defined[file]
        return known and nodeid not in deleted

    for change in line_changes:
        path = change.new_path
        source = _read_text(config.root, path) if path is not None else None
        before = read_before(change.old_path) if change.old_path is not None else None
        if path is None or source is None or before is None:
            continue
        module = language.module_for_path(path, config)
        is_test = language.is_test_file(PurePosixPath(path))
        if not change.old_lines | change.new_lines:
            continue  # comments, or a release number and nothing else
        if not analysis.loads_differently(before, source, alone=is_test and module is None):
            continue
        ran = set(store.tests_covering(change.old_path or path, _every_line(before)))
        selected = [test.path for test in selection.tests if can_run(test.path)]
        if any(nodeid in ran for nodeid in selected):
            continue
        # Not a test file pytest does not collect: of another package, in a skipped folder.
        files = {
            str(file)
            for file in language.test_files(config.root, config.test_paths)
            if (is_test and str(file) == path)
            or (module is not None and module in analysis.reach_into(file, {module}))
        }
        if any(nodeid.split("::", 1)[0] in files for nodeid in selected):
            continue
        if passed is None:
            results = store.test_results()
            took = {n: result.duration for n, result in results.items()}
            passed = sorted(
                (n for n, result in results.items() if result.outcome == "passed"),
                key=lambda n: (took[n], n),
            )
        cheapest = next((n for n in passed if n in ran and can_run(n)), None) or next(
            (n for n in passed if n.split("::", 1)[0] in files and can_run(n)), None
        )
        if cheapest is None:
            if path not in files:
                continue
            cheapest = path  # a test file no test of which passed: pytest still loads it
        selection.tests = sorted(
            [*selection.tests, SelectedTest(path=cheapest, reasons=(LOADS.format(path),))],
            key=lambda test: test.path,
        )


class _DeletedTests:
    """The tests the change deleted, which the map can still name.

    A test whose file is gone, or whose name or class was in its file at the
    map's version and is not any more, was deleted.
    """

    def __init__(self, root: Path, read_before: Reader) -> None:
        self._root = root
        self._read_before = read_before
        self._now: dict[str, _Names | None] = {}
        self._before: dict[str, _Names | None] = {}

    def __contains__(self, nodeid: str) -> bool:
        file, _, rest = nodeid.partition("::")
        if not rest:
            return False
        if file not in self._now:
            self._now[file] = _names(_read_text(self._root, file))
        now = self._now[file]
        names = rest.split("[", 1)[0].split("::")
        gone = names if now is None else [name for name in names if name not in now]
        if not gone:
            return False
        if file not in self._before:
            self._before[file] = _names(self._read_before(file))
        before = self._before[file]
        return before is not None and any(name in before for name in gone)


class _Names:
    """The names a text holds, each as a whole word when it is one."""

    def __init__(self, text: str) -> None:
        self._text = text
        self._words = set(re.findall(r"\w+", text))

    def __contains__(self, name: str) -> bool:
        return name in self._words if name.isidentifier() else name in self._text


def _names(text: str | None) -> _Names | None:
    return None if text is None else _Names(text)


def _drop_deleted_tests(
    selection: EngineSelection, config: Config, read_before: Reader | None
) -> None:
    """Leave out tests the change deleted: asking pytest for them would fail the run."""
    if read_before is not None:
        deleted = _DeletedTests(config.root, read_before)
        selection.tests = [test for test in selection.tests if test.path not in deleted]


def _widen_to_new_cases(selection: EngineSelection, store: CoverageMap) -> None:
    """Name a parametrized test itself when every case of it the map knows is selected.

    The cases can come from the changed code (``parametrize("n", cases())``):
    a new one has an id the map never saw, and only the test's own name brings it.
    """
    chosen = {test.path: list(test.reasons) for test in selection.tests}
    functions = {nodeid.split("[", 1)[0] for nodeid in chosen if "[" in nodeid} - chosen.keys()
    if not functions:
        return
    cases: dict[str, list[str]] = {name: [] for name in functions}
    for nodeid in store.test_ids():
        function, case, _ = nodeid.partition("[")
        if case and function in cases:
            cases[function].append(nodeid)
    whole = {name for name, known in cases.items() if known and all(n in chosen for n in known)}
    merged: dict[str, list[str]] = {}
    for nodeid, reasons in chosen.items():
        function = nodeid.split("[", 1)[0]
        merged.setdefault(function if function in whole else nodeid, []).extend(reasons)
    selection.tests = [
        SelectedTest(path=nodeid, reasons=tuple(dict.fromkeys(why)))
        for nodeid, why in sorted(merged.items())
    ]


def _every_line(source: str) -> set[int]:
    return set(range(1, source.count("\n") + 2))


def _add_users_of_changed_test_modules(
    static: SelectorResult,
    store: CoverageMap,
    line_changes: list[FileLineChanges],
    coverage: SelectorResult,
    analysis: Analysis,
    read_before: Reader,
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
        old = read_before(path)
        if old is None:
            continue
        users = store.tests_covering(path, _every_line(old))
        for nodeid in users:
            if nodeid.split("::", 1)[0] != path:
                static.add(nodeid, f"uses {path}, whose module-level code changed")


def _add_tests_new_since_map(
    static: SelectorResult, store: CoverageMap, analysis: Analysis, names: list[str]
) -> None:
    """Select tests the map has never seen, in test files changed since it was recorded.

    A test added after the map knows nothing of the code it runs, so any
    change may affect it. Tests added since the base are selected anyway, as
    their file changed; this catches those added between the map and the base.
    """
    if not store.complete:
        return
    root = analysis.config.root
    known = {nodeid.split("[", 1)[0] for nodeid in store.test_ids()}
    test_paths = analysis.config.test_paths
    for name in names:
        file = PurePosixPath(name)
        if not analysis.language.is_test_file(file) or name in static.tests:
            continue
        # Only the suite this map is for: in a monorepo, another package's tests
        # are not run from here (they may not even import side by side).
        if not any(d in ("", ".") or file.is_relative_to(d) for d in test_paths):
            continue
        try:
            source = (root / file).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for test in analysis.language.tests_in_file(source):
            nodeid = f"{name}::{test}"
            if nodeid not in known:
                static.add(nodeid, "added since the coverage map was recorded")


def _drop_uncollected_test_files(
    static: SelectorResult,
    store: CoverageMap,
    analysis: Analysis,
    since_map: Sequence[ChangedFile],
    read_before: Reader,
) -> None:
    """Leave out test files the suite does not collect.

    A file that held tests when the map was recorded, of which pytest
    collected none, is kept out of the suite by its configuration
    (``norecursedirs``, ``collect_ignore``, ``--ignore``): naming it on the
    command line would collect it anyway, often failing (marshmallow's mypy
    test cases). A file added since the map, or that held no tests then, is
    kept: nothing says yet whether it belongs to the suite.
    """
    skipped = analysis.config.skip_dirs
    for nodeid in list(static.tests):
        if skipped and runner_skips(nodeid.split("::", 1)[0], skipped, analysis.config.test_paths):
            del static.tests[nodeid]
    if not store.complete:
        return
    collected = {nodeid.split("::", 1)[0] for nodeid in store.test_ids()}
    added = {c.path for c in since_map if c.status in ("added", "renamed")}
    root = analysis.config.root
    for nodeid in list(static.tests):
        path = nodeid.split("::", 1)[0]
        if path in collected or path in added:
            continue
        changed = any(c.path == path for c in since_map)
        try:
            before = read_before(path) if changed else (root / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            before = None
        if before is not None and analysis.language.tests_in_file(before):
            del static.tests[nodeid]


def runner_skips(path: str, patterns: tuple[str, ...], test_paths: tuple[str, ...] = ()) -> bool:
    """Whether ``path`` sits in a folder the test runner never looks into.

    As pytest matches ``norecursedirs``: a pattern without a slash against
    each folder's name, one with a slash against the end of its path. A test
    path named in the configuration, and the folders above it, are searched anyway.
    """
    parts = PurePosixPath(path).parts[:-1]
    named = {PurePosixPath(p) for p in test_paths}
    for depth in range(1, len(parts) + 1):
        folder = "/".join(parts[:depth])
        if any(PurePosixPath(t).is_relative_to(folder) for t in named):
            continue
        name = parts[depth - 1]
        for pattern in patterns:
            if "/" in pattern:
                if fnmatch(f"/{folder}", f"*/{pattern.strip('/')}"):
                    return True
            elif fnmatch(name, pattern):
                return True
    return False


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
