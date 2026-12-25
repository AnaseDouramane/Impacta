"""Pytest plugin: ``pytest --impacta`` runs only the tests your changes affect.

Installed through the ``pytest11`` entry point, so it is available wherever
Impacta is installed. It does nothing unless ``--impacta`` (or
``--impacta-all``) is passed, for example through ``addopts``.

There is nothing to set up. The first run with ``--impacta`` runs the tests
as usual and records which lines each one executes. Every later run selects
the tests that the changes since the previous run affect, runs them, and
folds what they executed back into the map, so it is always up to date.
Changes are found by comparing file contents, so git is not needed, and
uncommitted work counts like any other change.

It works with the rest of pytest: ``-k``, ``-m``, paths and ``-x`` narrow the
run as usual (affected tests they leave out stay owed a run, and are selected
until they run), ``--lf`` and pytest-xdist work too, and failing tests run
first and keep being selected until they pass.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from impacta.config import Config
    from impacta.engine import EngineSelection
    from impacta.recording import Recorded, RunStart

ENV_SELECTION = "IMPACTA_SELECTION"
# The main pytest process, so that its pytest-xdist workers (its children) know
# they are workers. PYTEST_XDIST_WORKER alone is not enough: a test that runs
# pytest in a subprocess inherits it.
ENV_MAIN_PID = "IMPACTA_MAIN_PID"
WORK_DIR = "pytest"
_EVERYTHING = "__all__"
FIRST_RUN = "impacta: no coverage map yet; running the tests once to record it"


@dataclass
class _Session:
    """What the plugin knows during one pytest run, in the main process."""

    project: Config
    start: RunStart | None
    selection: EngineSelection | None
    work_dir: Path
    run_all: bool
    measuring: bool
    note: str = ""
    exitstatus: int | None = None
    deselected: int = 0
    kept: int | None = None  # tests collected and selected, when this process collected
    partial_coverage: str = ""  # what to know of pytest-cov's report, when it is not the suite's
    missing: list[str] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)


_SESSION: pytest.StashKey[_Session] = pytest.StashKey()


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("impacta", "Impacta test selection")
    group.addoption(
        "--impacta",
        action="store_true",
        default=False,
        help="Run only the tests affected by changes since the last run, and keep "
        "the coverage map up to date.",
    )
    group.addoption(
        "--impacta-all",
        action="store_true",
        default=False,
        help="Run every test, and rebuild the coverage map from what they run.",
    )
    group.addoption(
        "--impacta-base",
        default=None,
        metavar="REF",
        help="Only count changes since this git ref (default: every change since the "
        "map was last updated).",
    )
    group.addoption(
        "--impacta-budget",
        type=float,
        default=None,
        metavar="SECONDS",
        help="Keep only the riskiest affected tests that fit in this many seconds.",
    )
    group.addoption(
        "--impacta-env",
        default=None,
        metavar="NAME",
        help="Keep a separate map for this environment (a tox env, a CI matrix entry).",
    )


def _active(namespace: object) -> bool:
    return bool(getattr(namespace, "impacta", False) or getattr(namespace, "impacta_all", False))


@pytest.hookimpl(tryfirst=True)
def pytest_load_initial_conftests(
    early_config: pytest.Config, parser: pytest.Parser, args: list[str]
) -> None:
    namespace = early_config.known_args_namespace
    if not _active(namespace):
        return
    from impacta import coverage_plugin

    if _is_worker():
        # A pytest-xdist worker: the main process chose the tests and set up
        # where coverage goes; measure only.
        if os.environ.get(coverage_plugin.ENV_DATA_FILE):
            _measure(early_config)
        return
    from impacta.errors import UserError

    try:
        session = _begin(early_config)
    except UserError as exc:
        raise pytest.UsageError(f"impacta: {exc}") from exc
    early_config.stash[_SESSION] = session
    if session.measuring:
        _measure(early_config)


def _is_worker() -> bool:
    """Whether this process is a pytest-xdist worker of an ``--impacta`` run.

    execnet starts workers with ``python -c`` as children of the main process
    (on Windows through a launcher, so the parent pid alone is not enough). A
    test that runs pytest itself inherits the variables but runs ``-m pytest``.
    """
    if not os.environ.get("PYTEST_XDIST_WORKER") or not os.environ.get(ENV_MAIN_PID):
        return False
    return os.environ[ENV_MAIN_PID] == str(os.getppid()) or sys.argv[:1] == ["-c"]


def _begin(early_config: pytest.Config) -> _Session:
    from impacta import coverage_plugin
    from impacta.config import load_config
    from impacta.coverage import session_dir
    from impacta.engine import select
    from impacta.recording import NO_MAP, start_run

    namespace = early_config.known_args_namespace
    project = load_config(early_config.rootpath)
    environment = getattr(namespace, "impacta_env", None)
    if environment:
        project = dataclasses.replace(project, environment=environment)
    run_all = bool(getattr(namespace, "impacta_all", False))
    selection = None
    if not run_all:
        selection = select(
            project,
            base=getattr(namespace, "impacta_base", None),
            budget_seconds=getattr(namespace, "impacta_budget", None),
            runner=sys.executable,  # this interpreter runs the tests, whatever recorded the map
        )
    start = start_run(project, selection)
    note = ""
    if start.reasons == [NO_MAP]:
        run_all = True
        note = FIRST_RUN
    elif selection is not None and selection.needs_full_suite:
        run_all = True
    work_dir = session_dir(project.store_path / WORK_DIR)
    measuring, why_not = _can_measure(early_config)
    if not measuring:
        note = (
            f"impacta: {why_not}; with Python {sys.version_info[0]}.{sys.version_info[1]} only one "
            "of the two can measure, and the map stays as it is"
        )
    session = _Session(
        project=project,
        start=start,
        selection=selection,
        work_dir=work_dir,
        run_all=run_all,
        measuring=measuring,
        note=note,
    )
    wanted = _EVERYTHING if run_all or selection is None else selection.nodeids
    selection_file = work_dir / "selection.json"
    selection_file.write_text(json.dumps(wanted), encoding="utf-8")
    env = {
        ENV_SELECTION: str(selection_file),
        ENV_MAIN_PID: str(os.getpid()),
        coverage_plugin.ENV_ROOT: str(project.root),
    }
    if measuring:
        measured = dict.fromkeys([*project.source_paths, *project.test_paths])
        env |= {
            coverage_plugin.ENV_DATA_FILE: str(work_dir / ".coverage"),
            coverage_plugin.ENV_CHILDREN: "1" if project.measure_children else "0",
            coverage_plugin.ENV_SOURCES: os.pathsep.join(
                str(project.root / path) for path in measured
            ),
            coverage_plugin.ENV_REPORT: str(work_dir / "results.json"),
            coverage_plugin.ENV_COLLECTION: str(work_dir / "collection.json"),
        }
    # Set in the environment so that pytest-xdist workers, started later, see it too.
    for left in (coverage_plugin.ENV_RUN_ONLY, coverage_plugin.ENV_PARTIAL):
        os.environ.pop(left, None)  # by an outer impacta run
    os.environ.update(env)
    return session


def _can_measure(config: pytest.Config) -> tuple[bool, str]:
    """Whether this run can record coverage beside what else measures it, and why not."""
    import coverage

    from impacta.coverage_plugin import beside_others, beside_pytest_cov

    current = coverage.Coverage.current()
    if current is not None and _measured_as_a_child():
        # This pytest runs inside a test of another Impacta run, which measures
        # its child processes. This run's own map comes first.
        with contextlib.suppress(Exception):
            current.stop()
            current.save()
        current = coverage.Coverage.current()
    with_pytest_cov = beside_pytest_cov(config)
    if beside_others() or (current is None and not with_pytest_cov):
        return True, ""
    if with_pytest_cov:
        return False, "pytest-cov is measuring this run (add --no-cov to update the map)"
    return False, "coverage.py is already measuring this run"


def _measured_as_a_child() -> bool:
    from impacta.touches import CHILD_CONFIG, COVERAGE_PROCESS_START

    return Path(os.environ.get(COVERAGE_PROCESS_START, "")).name == CHILD_CONFIG


def _measure(config: pytest.Config) -> None:
    from impacta import coverage_plugin

    if not config.pluginmanager.is_registered(coverage_plugin):
        config.pluginmanager.register(coverage_plugin, "impacta.coverage_plugin")
    coverage_plugin.start()


@pytest.hookimpl(trylast=True)
def pytest_sessionstart(session: pytest.Session) -> None:
    state = session.config.stash.get(_SESSION, None)
    if state is not None and state.selection is not None and not state.run_all:
        from impacta.coverage_plugin import report_on_some_tests

        none = not state.selection.tests
        state.partial_coverage = report_on_some_tests(session.config, none=none)


def pytest_collection_modifyitems(
    session: pytest.Session, config: pytest.Config, items: list[pytest.Item]
) -> None:
    if not _active(config.option) or (_SESSION not in config.stash and not _is_worker()):
        return
    wanted = _wanted()
    if wanted is None:
        return
    from impacta.coverage_plugin import Wanted, cases_found, missing, project_nodeid
    from impacta.recording import covers

    ids = {id(item): project_nodeid(item.nodeid, config.rootpath) for item in items}
    if wanted != _EVERYTHING:
        chosen = cases_found(set(wanted), ids.values())
        state = config.stash.get(_SESSION, None)
        if state is not None:
            state.missing = missing(chosen, list(ids.values()))
        keep: list[pytest.Item] = []
        drop: list[pytest.Item] = []
        asked = Wanted(chosen)
        for item in items:
            (keep if asked.selects(ids[id(item)]) else drop).append(item)
        if state is not None:
            state.kept = len(keep)
        if drop:
            config.hook.pytest_deselected(items=drop)
            items[:] = keep
            state = config.stash.get(_SESSION, None)
            if state is not None:
                state.deselected = len(drop)
    failing = _failing(config)
    if failing:
        # Failing tests first, like --failed-first; the rest keep pytest's order.
        items.sort(key=lambda item: not any(covers(f, ids[id(item)]) for f in failing))


def _wanted() -> list[str] | str | None:
    path = os.environ.get(ENV_SELECTION)
    if not path:
        return None
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if value == _EVERYTHING:
        return _EVERYTHING
    return [str(nodeid) for nodeid in value] if isinstance(value, list) else None


def _failing(config: pytest.Config) -> list[str]:
    from impacta.recording import FAILED

    state = config.stash.get(_SESSION, None)
    if state is None or state.selection is None:
        return []
    return [test.path for test in state.selection.tests if FAILED in test.reasons]


def pytest_report_collectionfinish(config: pytest.Config, items: list[pytest.Item]) -> list[str]:
    state = config.stash.get(_SESSION, None)
    if state is None:
        return []
    lines = [state.note] if state.note else []
    selection = state.selection
    if selection is None or state.start is None or state.note == FIRST_RUN:
        if not lines:
            lines.append("impacta: running every test and recording what they execute")
        return lines
    if selection.needs_full_suite:
        lines.append("impacta: running the full suite")
        lines += [f"  {reason}" for reason in selection.full_suite_reasons]
        return lines
    changed = len(selection.changed_files)
    # Count what will run: selected tests outside what pytest was asked to run,
    # or deselected afterwards by other options (-m, -k), do not count here.
    count = len(selection.tests) if state.kept is None else min(state.kept, len(items))
    lines.append(
        f"impacta: {count} selected, {state.deselected} deselected; "
        f"{changed} file(s) changed since {selection.since}"
    )
    if selection.warning:
        lines.append(f"impacta: {selection.warning}")
    if selection.dropped_by_budget:
        lines.append(f"impacta: {len(selection.dropped_by_budget)} left out by the time budget")
    return lines


@pytest.hookimpl(trylast=True)  # after pytest-cov's report
def pytest_terminal_summary(terminalreporter: object, config: pytest.Config) -> None:
    state = config.stash.get(_SESSION, None)
    if state is not None:
        from impacta.coverage_plugin import report_missing

        report_missing(terminalreporter, state.missing)
        if state.partial_coverage:
            _say(config, f"impacta: {state.partial_coverage}")


def pytest_report_header(config: pytest.Config) -> list[str]:
    # With pytest-xdist the main process collects nothing, so say it here.
    if not getattr(config.option, "numprocesses", None):
        return []
    state = config.stash.get(_SESSION, None)
    if state is None or state.selection is None or state.run_all:
        return [state.note] if state is not None and state.note else []
    selection = state.selection
    return [
        f"impacta: {len(selection.tests)} affected test id(s); "
        f"{len(selection.changed_files)} file(s) changed since {selection.since}"
    ]


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> object:
    state = session.config.stash.get(_SESSION, None)
    if state is not None:
        state.exitstatus = int(exitstatus)
    result = yield
    # Nothing affected by the changes is a success, not "no tests collected".
    # Checked after the other plugins, some of which put the status back
    # (syrupy ORs it into its own).
    if (
        state is not None
        and not state.run_all
        and session.exitstatus == pytest.ExitCode.NO_TESTS_COLLECTED
    ):
        session.exitstatus = pytest.ExitCode.OK
    return result


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config: pytest.Config) -> None:
    state = config.stash.get(_SESSION, None)
    if state is None or not state.measuring:
        return
    from impacta import coverage_plugin

    coverage_plugin.finish()
    if state.exitstatus not in (0, 1, 5):
        _say(config, "impacta: the run did not finish; the map was not updated")
        return
    suspects = _unexplained_failures(state)
    try:
        recorded = _record(state)
    except Exception as exc:  # never fail the user's test run over bookkeeping
        _say(config, f"impacta: could not update the coverage map: {exc}")
        return
    if recorded.action == "kept":
        _say(config, f"impacta: the map was not updated ({recorded.detail})")
    elif recorded.pending_here:
        _say(
            config,
            f"impacta: {recorded.pending_here} test(s) will run again next time "
            "(failing, or affected but not run this time)",
        )
    if suspects:
        shown = " ".join(suspects[:3]) + (" ..." if len(suspects) > 3 else "")
        _say(
            config,
            f"impacta: {len(suspects)} test(s) failed although nothing they run changed; "
            "they may depend on a test that did not run (find it with: impacta check-order "
            f"{shown})",
        )


def _unexplained_failures(state: _Session) -> list[str]:
    """Tests that passed last time, failed now, and were selected for no change of theirs.

    A test selected only because it was owed a run, failing where it passed
    before, most likely needs state another test leaves behind.
    """
    from impacta.coverage import read_results
    from impacta.recording import FAILED, NO_MAP, owed_reasons
    from impacta.store import CoverageMap

    if state.start is None or state.start.reasons == [NO_MAP]:
        return []
    failed = [
        nodeid
        for nodeid, result in read_results(state.work_dir / "results.json").items()
        if result.outcome == "failed"
    ]
    if not failed or not state.project.map_path.is_file():
        return []
    if state.selection is not None and not state.run_all:
        owed_only = {
            test.path
            for test in state.selection.tests
            if test.reasons and set(test.reasons) <= {*owed_reasons(), FAILED}
        }
        failed = [nodeid for nodeid in failed if nodeid in owed_only]
    with CoverageMap.open(state.project) as store:
        before = store.test_results()
        candidates = [n for n in failed if n in before and before[n].outcome == "passed"]
        if not candidates:
            return []
        known = store.manifest()
        ran = store.files_run_by(candidates)
    current = state.start.manifest
    changed = {
        path
        for path in {*known, *current}
        if (known.get(path) is None) != (current.get(path) is None)
        or (path in known and path in current and known[path].sha != current[path].sha)
    }
    # A full run (CI's nightly --impacta-all) finds what a selection would not.
    return sorted(n for n in candidates if not ran.get(n, set()) & changed)


def _record(state: _Session) -> Recorded:
    from impacta.cache import ImportCache
    from impacta.coverage import combine_data, read_collection, read_coverage_data, read_results
    from impacta.importing import Layout
    from impacta.recorder import recorded
    from impacta.recording import finish_run

    assert state.start is not None
    data_file = state.work_dir / ".coverage"
    combine_data(state.work_dir, data_file)
    results = read_results(state.work_dir / "results.json")
    collection = read_collection(state.work_dir / "collection.json")
    if data_file.is_file() or recorded(state.work_dir):
        snapshot = read_coverage_data(
            data_file,
            state.project.root,
            results,
            state.project.outside_paths,
            Layout.of(state.project),
            ImportCache(state.project.store_path / "imports.json").parse,
        )
    else:
        from impacta.store import CoverageSnapshot

        snapshot = CoverageSnapshot(by_test={}, import_time={})
    whole = (
        collection is not None
        and state.deselected == 0
        and bool(collection.items)
        and all(item in results for item in collection.items)
        and _covers_suite(state.project, collection.files)
    )
    return finish_run(
        state.project,
        state.start,
        results,
        snapshot,
        collection=collection,
        whole_suite=whole,
    )


def _covers_suite(project: Config, files: dict[str, str]) -> bool:
    from impacta.languages import language_for

    language = language_for(project)
    wanted = {str(path) for path in language.test_files(project.root, project.test_paths)}
    return all(files.get(file) == "passed" for file in wanted)


def _say(config: pytest.Config, line: str) -> None:
    reporter = config.pluginmanager.get_plugin("terminalreporter")
    with contextlib.suppress(Exception):
        if reporter is not None:
            reporter.write_line(line)
            return
    print(line)
