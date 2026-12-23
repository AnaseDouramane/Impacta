"""Fold a test run back into the coverage map.

Every run teaches the map something. A run of the whole suite rebuilds it. A
run of some tests moves it forward: the tests that ran record what they ran
now, every other test keeps its lines, renumbered through the diff of each
file that changed, and the map's picture of the project becomes the project
as it was when the run started.

Moving forward is only safe if no test is left behind. Every test that a
change since the map affected must either have run, or stay *pending*: it is
then selected again, run after run, until it runs and passes. That covers
tests the user deselected (``-k``, a path), tests a ``-x`` stop never
reached, tests a time budget left out, failing tests, and test files that
could not be imported.
"""

from __future__ import annotations

import hashlib
import sys
import time
from collections.abc import Collection as Items
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from impacta.baseline import SKIPPED_DIRS, Manifest, scan, scan_only
from impacta.config import Config
from impacta.engine import EngineSelection
from impacta.engine import select as select_tests
from impacta.environment import ProbeError, probe, project_name
from impacta.git import GitError, ignored
from impacta.installed import InstalledCode, differing
from impacta.languages import language_for
from impacta.log import event, get_logger
from impacta.results import Collection, TestResult
from impacta.savings import record_savings
from impacta.store import CoverageMap, CoverageSnapshot
from impacta.touches import READ, SEEN

logger = get_logger("recording")

NO_MAP = "no coverage map yet"
FAILED = "failed in the last run"
NOT_COLLECTED = "could not be collected in the last run"
NOT_RUN_SINCE_BUILD = "has not run since the map was built"
NOT_COLLECTED_SINCE_BUILD = "not collected since the map was built"


def owed_reasons() -> set[str]:
    """Reasons a test is owed a run that say nothing about a change."""
    return {NOT_COLLECTED, NOT_RUN_SINCE_BUILD, NOT_COLLECTED_SINCE_BUILD}


@dataclass
class RunStart:
    """The project when a run started, and the tests its changes owed a run then."""

    manifest: Manifest
    owed: dict[str, str] = field(default_factory=dict)
    rebuild: bool = True  # no usable map, or a change only the whole suite can answer
    reasons: list[str] = field(default_factory=list)
    at: int = field(default_factory=time.time_ns)


def start_run(config: Config, selection: EngineSelection | None = None) -> RunStart:
    """Take stock before tests run.

    ``selection`` is the selection about to run. When it counts every change
    since the map (no git base), it already says what is owed; otherwise the
    changes since the map are selected here too.
    """
    since_map = selection
    if since_map is None or since_map.base is not None or since_map.manifest is None:
        since_map = select_tests(config)
    if since_map.manifest is None or since_map.strategy == "static":
        manifest = _scan(config)
        return RunStart(manifest=manifest, rebuild=True, reasons=[NO_MAP])
    owed = {test.path: "; ".join(test.reasons) for test in since_map.tests}
    for nodeid in since_map.dropped_by_budget:
        owed.setdefault(nodeid, "left out by the time budget")
    return RunStart(
        manifest=since_map.manifest,
        owed=owed,
        rebuild=since_map.needs_full_suite,
        reasons=list(since_map.full_suite_reasons),
    )


def start_build(config: Config) -> RunStart:
    """Take stock before a run of the whole suite that rebuilds the map."""
    return RunStart(manifest=_scan(config), rebuild=True, reasons=["map build"])


def _scan(config: Config) -> Manifest:
    if config.map_path.is_file():
        with CoverageMap.open(config) as store:
            return store.scan(config.root)
    skip = (config.store_dir,)
    return scan(config.root, skip=skip, outside=config.outside_paths)


def code_state(manifest: Manifest) -> str:
    """Identify the exact code a run ran: two runs with the same state ran the same code."""
    digest = hashlib.sha256()
    for path, state in sorted(manifest.items()):
        digest.update(f"{path}\0{state.sha}\n".encode())
    return digest.hexdigest()


@dataclass
class Recorded:
    """What a run did to the map."""

    action: str  # "built", "updated" or "kept"
    detail: str = ""
    pending: int = 0
    # Of those, the ones this run was asked for: tests outside what pytest was
    # asked to run (pytest tests/unit, in a project with tests/integration)
    # stay owed without being announced every run.
    pending_here: int = 0


def finish_run(
    config: Config,
    start: RunStart,
    results: Mapping[str, TestResult],
    snapshot: CoverageSnapshot,
    *,
    collection: Collection | None,
    whole_suite: bool,
    runner: str | None = None,
    complete: bool = True,
) -> Recorded:
    """Record a run's results and fold its coverage into the map.

    ``whole_suite`` says the run collected and finished every test, so it
    rebuilds the map from scratch. A run that starts without a usable map
    rebuilds it too, from whatever ran, when the runner says what it
    collected: the rest is pending (``complete`` False when the run was narrowed
    on purpose, as ``impacta map build -- tests/unit`` does). ``runner`` is the
    interpreter the tests ran in, whose packages the map records.
    """
    root = config.root
    with CoverageMap.open(config) as store:
        store.record_run(code_state(start.manifest), results)
        record_savings(
            store,
            full_suite=start.rebuild,
            ran_tests=len(results),
            ran_seconds=sum(r.duration for r in results.values()),
        )
        changed = _changed_during_run(store, root, start.manifest, snapshot.files)
        if changed:
            logger.warning(event("files changed while the tests ran", files=changed[:5]))
            return Recorded("kept", f"{', '.join(changed[:3])} changed while the tests ran")
        if snapshot.unmeasured:
            return Recorded("kept", _cannot_measure(snapshot.unmeasured))
        _track_ignored_files(store, root, start, results, snapshot)
        shas = {path: state.sha for path, state in start.manifest.items()}
        if whole_suite or (start.rebuild and collection is not None):
            store.set_installed_code(
                InstalledCode(snapshot.installed, differing(snapshot.installed, shas))
            )
            store.replace_all(snapshot, root, results, complete=complete)
            store.stamp(root, start.manifest)
            _record_environment(store, config, runner)
            pending = _not_run_since_build(config, results, collection)
            pending.update(_failures(results, collection))
            store.set_pending(pending)
            return Recorded("built", pending=len(pending), pending_here=_asked(pending, collection))
        if start.rebuild:
            return Recorded("kept", "the map needs a run of the whole suite")
        before = store.installed_code() or InstalledCode({}, {})
        copies = {**before.copies, **snapshot.installed}
        now = differing(copies, shas)
        outdated = sorted(path for path in now if before.differing.get(path) != now[path])
        if outdated:
            # These tests ran something else than the files the map would record.
            return Recorded("kept", outdated_copy(outdated))
        store.set_installed_code(InstalledCode(copies, now))
        owed = {**store.pending(), **start.owed}
        pending = still_owed(owed, results, collection, root)
        pending.update(_failures(results, collection))
        store.advance(
            snapshot,
            root,
            results,
            start.manifest,
            removed_tests=_removed_tests(store.test_ids(), collection, root),
        )
        store.set_pending(pending)
        store.stamp_commit(root)
        return Recorded("updated", pending=len(pending), pending_here=_asked(pending, collection))


def outdated_copy(paths: list[str]) -> str:
    """Say that tests run an installed copy that is not the project's code."""
    shown = ", ".join(paths[:3]) + (f" and {len(paths) - 3} more" if len(paths) > 3 else "")
    return (
        f"the tests run an installed copy of the project that differs in {shown}; "
        "install it again, or once with pip install -e ."
    )


def _cannot_measure(files: list[str]) -> str:
    return (
        f"the tests run an installed copy of the project that cannot be measured ({files[0]}); "
        "install it with pip install -e ."
    )


def _not_run_since_build(
    config: Config, results: Mapping[str, TestResult], collection: Collection | None
) -> dict[str, str]:
    """What a rebuild leaves out: tests collected but not run, and test files never collected.

    A first run can be narrowed (a path, ``-m "not slow"``, ``-x``). The map
    is built from what ran, and the rest is pending, so it is selected
    whenever a later run could run it, until it does.
    """
    if collection is None:
        return {}
    owed = dict.fromkeys(collection.items, NOT_RUN_SINCE_BUILD)
    language = language_for(config)
    for file in language.test_files(config.root, config.test_paths):
        name = str(file)
        if name in collection.files:
            continue
        # pytest looked where the file is and did not collect it (norecursedirs,
        # python_files, collect_ignore): it is not one of the suite's tests.
        if any(_within(arg, name) for arg in collection.args):
            continue
        owed[name] = NOT_COLLECTED_SINCE_BUILD
    return still_owed(owed, results, collection, config.root)


def _record_environment(store: CoverageMap, config: Config, runner: str | None) -> None:
    if config.language != "python":
        return
    try:
        store.set_environment(probe(runner or sys.executable, project_name(config.root)))
    except ProbeError as exc:
        logger.warning(event("cannot record the test environment", error=str(exc)))


def _changed_during_run(
    store: CoverageMap, root: Path, manifest: Manifest, measured: Items[str]
) -> list[str]:
    """Measured files whose content is not what it was when the run started."""
    if not measured:
        return []
    now = store.scan(root, manifest)
    return sorted(
        path
        for path in measured
        if path in manifest and (path not in now or now[path].sha != manifest[path].sha)
    )


MAX_EXTRA_FILES = 5000
# Never the project's data, whoever looks there.
_TOOL_DIRS = SKIPPED_DIRS - {"build", "dist"}


def _track_ignored_files(
    store: CoverageMap,
    root: Path,
    start: RunStart,
    results: Mapping[str, TestResult],
    snapshot: CoverageSnapshot,
) -> None:
    """Follow from now on the files git ignores that this run depended on.

    A generated module, a local ``.env``, a data set too big to commit: the
    tests read them, and git says nothing when they change. What the run
    itself wrote is its output, and is not followed.
    """
    before = set(store.extra_files())
    wanted = set(before)
    for touched in (*(r.touched for r in results.values()), *snapshot.import_touched.values()):
        wanted.update(touched.get(READ, ()), touched.get(SEEN, ()))
    wanted |= snapshot.files
    wanted = {
        path
        for path in wanted
        if (path in before or path not in start.manifest)
        and not path.startswith("../")
        and _TOOL_DIRS.isdisjoint(path.split("/"))
    }
    new = wanted - before
    try:
        # What git does not ignore shows by itself when it changes, or appears.
        wanted = before | ignored(root, new)
    except GitError:  # no repository: only the folders of build products are left out
        wanted = before | {path for path in new if set(path.split("/")[:-1]) & SKIPPED_DIRS}
    if not wanted:
        return
    now = scan_only(root, wanted, start.manifest)
    for path in sorted(wanted):
        state, known = now.get(path), start.manifest.get(path)
        ours = state != known if path in before else state is not None and state.mtime_ns > start.at
        if ours:
            wanted.discard(path)
            start.manifest.pop(path, None)
        elif state is not None:
            start.manifest[path] = state
    store.set_extra_files(sorted(wanted)[:MAX_EXTRA_FILES])


def covers(selected: str, nodeid: str) -> bool:
    """Whether running ``nodeid`` is part of running the selected id (a file, class or test)."""
    return (
        nodeid == selected
        or nodeid.startswith(f"{selected}::")
        or (nodeid.startswith(f"{selected}[") and "::" in selected)
    )


def still_owed(
    owed: Mapping[str, str],
    results: Mapping[str, TestResult],
    collection: Collection | None,
    root: Path,
) -> dict[str, str]:
    """The owed tests this run did not settle.

    With the runner's collection, an owed id is settled when every collected
    test it names ran, or when it names no test any more (it was deleted).
    Either needs the runner to have collected all the id could name: its
    whole file, or the id itself (or something holding it) asked for by
    name. Without the collection, one run test settles the id. An id whose
    file is gone is settled too.
    """
    left: dict[str, str] = {}
    exists: dict[str, bool] = {}
    for selected, reason in owed.items():
        file = selected.split("::", 1)[0]
        if file not in exists:
            exists[file] = (root / file).exists()
        if not exists[file]:
            continue
        if collection is None:
            if not any(covers(selected, nodeid) for nodeid in results):
                left[selected] = reason
            continue
        status = collection.files.get(file)
        asked = any(_within(arg, selected) for arg in collection.args)
        if status not in ("passed", "partial") or (status == "partial" and not asked):
            left[selected] = reason  # not collected this time, or not all of it
            continue
        if selected in collection.items:
            named = [selected]  # a test: nothing else is part of it
        else:
            named = [item for item in collection.by_file.get(file, ()) if covers(selected, item)]
        if any(item not in results for item in named):
            left[selected] = reason
    return left


def _asked(pending: Mapping[str, str], collection: Collection | None) -> int:
    """How many of ``pending`` the run's arguments include."""
    if collection is None or not collection.args:
        return len(pending)
    return sum(1 for nodeid in pending if any(_within(arg, nodeid) for arg in collection.args))


def _within(arg: str, selected: str) -> bool:
    """Whether asking the runner for ``arg`` collects everything ``selected`` names."""
    arg = arg.rstrip("/")
    if arg in ("", "."):
        return True
    file = selected.split("::", 1)[0]
    return covers(arg, selected) or file.startswith(f"{arg}/")


def _failures(results: Mapping[str, TestResult], collection: Collection | None) -> dict[str, str]:
    pending = {nodeid: FAILED for nodeid, r in results.items() if r.outcome == "failed"}
    if collection is not None:
        for file in collection.failed_files:
            pending[file] = NOT_COLLECTED
    return pending


def _removed_tests(known: list[str], collection: Collection | None, root: Path) -> list[str]:
    """Tests the map knows that no longer exist."""
    removed = [nodeid for nodeid in known if not (root / nodeid.split("::", 1)[0]).exists()]
    if collection is not None:
        removed += [
            nodeid
            for nodeid in known
            if collection.files.get(nodeid.split("::", 1)[0]) == "passed"
            and nodeid not in collection.items
        ]
    return sorted(set(removed))
