"""Pytest plugin that records which lines each test executes.

Impacta loads it with ``-p impacta.coverage_plugin`` and passes its settings
through environment variables. Lines run while a test executes are recorded
under a coverage *context* named after the test's node id. Lines run outside
any test, such as module-level code executed at import time, are recorded
under the empty context.

A fixture with a wider scope than the function runs once, inside whichever
test needs it first. Its setup is recorded under a context of its own, and
each test lists the wider fixtures it uses, so that every one of them gets
those lines, not only the first.

It also records what pytest collected before anything was deselected, so
that Impacta knows which tests a run left out on purpose.
"""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Sequence
from pathlib import Path

import coverage
import pytest

ENV_DATA_FILE = "IMPACTA_COVERAGE_DATA"
ENV_SOURCES = "IMPACTA_COVERAGE_SOURCES"
ENV_REPORT = "IMPACTA_REPORT"
ENV_COLLECTION = "IMPACTA_COLLECTION"
# The project root, when pytest's rootdir may differ: node ids are made relative to it.
ENV_ROOT = "IMPACTA_ROOT"
# A JSON list of the test ids to run. Impacta passes their files to pytest and
# keeps the matching tests here: an id pytest cannot find (a test deleted since
# the map was recorded) then selects nothing instead of failing the run.
ENV_RUN_ONLY = "IMPACTA_RUN_ONLY"
# Coverage context of a wider fixture's setup. Node ids never start with "@".
FIXTURE_CONTEXT = "@fixture:"

_coverage: coverage.Coverage | None = None
_results: dict[str, dict[str, object]] = {}
_items: set[str] = set()  # every test collected, deselected or not
_files: dict[str, str] = {}  # test file -> "passed" or "failed" collection
_args: list[str] = []  # what pytest was asked to collect, as project node ids
_current = ""  # the context of the test being run
_rootpath: Path | None = None
_finished = False


def project_nodeid(nodeid: str, rootpath: Path | None = None) -> str:
    """``nodeid`` with its file relative to the project root instead of pytest's rootdir."""
    root = os.environ.get(ENV_ROOT)
    base = rootpath or _rootpath
    if not root or base is None:
        return nodeid
    file, sep, rest = nodeid.partition("::")
    try:
        relative = Path(os.path.relpath(base / file, root)).as_posix()
    except ValueError:  # another drive on Windows
        return nodeid
    return f"{relative}{sep}{rest}"


def start() -> None:
    """Start measuring, if Impacta set this process up to. Safe to call twice."""
    global _coverage
    data_file = os.environ.get(ENV_DATA_FILE)
    if _coverage is not None or not data_file:
        return
    sources = [path for path in os.environ.get(ENV_SOURCES, "").split(os.pathsep) if path]
    _coverage = coverage.Coverage(
        data_file=data_file,
        # One data file per process, so pytest-xdist workers do not overwrite
        # each other. Impacta combines them after the run.
        data_suffix=True,
        source=sources or None,
        config_file=False,
        branch=False,
    )
    # The sys.monitoring core (the default on Python 3.14) records each line
    # only the first time it runs, so later tests would not see it. Per-test
    # contexts need every execution, which the C tracer records.
    _coverage.set_option("run:core", "ctrace")
    # With pytest-xdist the main process runs no test, and has nothing to report.
    _coverage.set_option("run:disable_warnings", ["no-data-collected"])
    global _owner
    _owner = os.getpid()
    if hasattr(os, "register_at_fork") and not _fork_hook:
        os.register_at_fork(after_in_child=_stop_in_child)
        _fork_hook.append(True)
    _coverage.start()


_owner = 0  # the process that started measuring
_fork_hook: list[bool] = []


def _stop_in_child() -> None:
    """Stop measuring in a process forked by a test (multiprocessing, os.fork).

    The child inherits the tracer and coverage.py's open SQLite connection to
    the parent's data file. Writing through it corrupts that file, and the
    tracer can change what the child does (SQLAlchemy's tests that fork fail
    under it). The child's lines are not attributed to the test, as for any
    other subprocess.
    """
    global _coverage
    if _coverage is None or os.getpid() == _owner:
        return
    measuring, _coverage = _coverage, None
    with contextlib.suppress(Exception):
        measuring.stop()


@pytest.hookimpl(tryfirst=True)
def pytest_load_initial_conftests(early_config: pytest.Config) -> None:
    # Start before conftest files are imported, so their imports are measured too.
    start()


def pytest_configure(config: pytest.Config) -> None:
    global _rootpath
    _rootpath = config.rootpath
    _args[:] = [_arg_nodeid(config, arg) for arg in config.args]
    start()


def _arg_nodeid(config: pytest.Config, arg: str) -> str:
    """A command-line path or node id, relative to pytest's rootdir, then to the project."""
    path, sep, rest = arg.partition("::")
    absolute = (config.invocation_params.dir / path).resolve()
    try:
        relative = absolute.relative_to(config.rootpath.resolve()).as_posix()
    except ValueError:
        return arg
    return project_nodeid(f"{relative}{sep}{rest}")


def pytest_deselected(items: Sequence[pytest.Item]) -> None:
    _items.update(project_nodeid(item.nodeid) for item in items)


def pytest_collection_finish(session: pytest.Session) -> None:
    # The final list, not each item as collected: plugins replace items while
    # collecting (SQLAlchemy turns each test class into one per database).
    # Deselected tests still exist, so they were added above.
    _items.update(project_nodeid(item.nodeid) for item in session.items)


def selected(nodeid: str, wanted: set[str]) -> bool:
    """Whether a test is part of what ``wanted`` names: itself, a class, a file or a folder."""
    names = {nodeid, nodeid.split("[", 1)[0]}
    file, _, rest = nodeid.partition("::")
    names.add(file)
    parts = rest.split("::")
    for index in range(1, len(parts)):
        names.add("::".join([file, *parts[:index]]))
    if names & wanted:
        return True
    return any(
        "::" not in name and (name in (".", "") or file.startswith(f"{name.rstrip('/')}/"))
        for name in wanted
    )


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(
    session: pytest.Session, config: pytest.Config, items: list[pytest.Item]
) -> None:
    path = os.environ.get(ENV_RUN_ONLY)
    if not path:
        return
    try:
        wanted = {str(nodeid) for nodeid in json.loads(Path(path).read_text(encoding="utf-8"))}
    except (OSError, ValueError):
        return
    keep: list[pytest.Item] = []
    drop: list[pytest.Item] = []
    ids = [project_nodeid(item.nodeid) for item in items]
    for item, nodeid in zip(items, ids, strict=True):
        (keep if selected(nodeid, wanted) else drop).append(item)
    _missing[:] = missing(wanted, ids)
    if drop:
        config.hook.pytest_deselected(items=drop)
        items[:] = keep


_missing: list[str] = []


def missing(wanted: set[str], collected: list[str]) -> list[str]:
    """Selected tests, named by id, that pytest collected no test for.

    Their file was collected, so the test is gone: renamed, deleted, or, if
    nobody meant it, made to disappear by a change (a generated test whose
    name the change altered). The full suite would not show that as a
    failure either, so it is said out loud.
    """
    present = set(collected)
    by_file: dict[str, list[str]] = {}
    for item in collected:
        by_file.setdefault(item.split("::", 1)[0], []).append(item)
    return sorted(
        nodeid
        for nodeid in wanted
        if "::" in nodeid
        and nodeid not in present
        and nodeid.split("::", 1)[0] in by_file
        and not any(selected(item, {nodeid}) for item in by_file[nodeid.split("::", 1)[0]])
    )


def report_missing(terminal: object, gone: list[str]) -> None:
    """One line about selected tests that no longer exist, and a few of their ids."""
    if not gone:
        return
    shown = ", ".join(gone[:5]) + (f" and {len(gone) - 5} more" if len(gone) > 5 else "")
    line = (
        f"impacta: {len(gone)} selected test(s) no longer exist: {shown}. If no one "
        "renamed or deleted them, a change made them disappear."
    )
    writer = getattr(terminal, "write_line", None)
    if writer is not None:
        writer(line, yellow=True)


def pytest_terminal_summary(terminalreporter: object) -> None:
    report_missing(terminalreporter, _missing)


def pytest_collectreport(report: pytest.CollectReport) -> None:
    nodeid = report.nodeid
    if not nodeid or "::" in nodeid or _rootpath is None or not (_rootpath / nodeid).is_file():
        return
    file = project_nodeid(nodeid)
    if report.failed or _files.get(file) == "failed":
        _files[file] = "failed"
    else:
        _files[file] = "passed"


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item: pytest.Item, nextitem: pytest.Item | None) -> object:
    global _current
    nodeid = project_nodeid(item.nodeid)
    result = _results.setdefault(nodeid, {"outcome": "passed", "duration": 0.0})
    result["fixtures"] = _wider_fixtures(item)
    _current = nodeid
    if _coverage is not None:
        _coverage.switch_context(nodeid)
    try:
        return (yield)
    finally:
        _current = ""
        if _coverage is not None:
            _coverage.switch_context("")


@pytest.hookimpl(wrapper=True)
def pytest_fixture_setup(fixturedef: pytest.FixtureDef[object], request: object) -> object:
    if _coverage is None or fixturedef.scope == "function":
        return (yield)
    _coverage.switch_context(f"{FIXTURE_CONTEXT}{fixturedef.argname}")
    try:
        return (yield)
    finally:
        _coverage.switch_context(_current)


def _wider_fixtures(item: pytest.Item) -> list[str]:
    """Fixtures the test uses whose scope is wider than the function."""
    info = getattr(item, "_fixtureinfo", None)
    definitions = getattr(info, "name2fixturedefs", None)
    if not isinstance(definitions, dict):
        return sorted(getattr(item, "fixturenames", ()))  # every fixture: more, never less
    return sorted(
        name
        for name, defs in definitions.items()
        if defs and getattr(defs[-1], "scope", "function") != "function"
    )


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    result = _results.setdefault(
        project_nodeid(report.nodeid), {"outcome": "passed", "duration": 0.0}
    )
    result["duration"] = float(str(result["duration"])) + report.duration
    if report.failed:
        result["outcome"] = "failed"
        if "message" not in result:
            from impacta.failures import compact_failure

            result["message"] = compact_failure(report.longreprtext)
    elif report.skipped and result["outcome"] == "passed":
        result["outcome"] = "skipped"


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config: pytest.Config) -> None:
    finish()


def finish() -> None:
    """Stop measuring and write what this process saw. Safe to call twice."""
    global _coverage, _finished
    if _finished:
        return
    _finished = True
    pid = os.getpid()
    report_path = os.environ.get(ENV_REPORT)
    if report_path and _results:
        # With pytest-xdist, the controller and every worker write their own file.
        target = Path(f"{report_path}.{pid}")
        target.write_text(json.dumps(_results, sort_keys=True), encoding="utf-8")
    collection_path = os.environ.get(ENV_COLLECTION)
    if collection_path and (_items or _files):
        # Asked for single tests, pytest collects them without reporting their
        # module: those files were only partly collected.
        files = dict(_files)
        for item in _items:
            files.setdefault(item.split("::", 1)[0], "partial")
        payload = {"items": sorted(_items), "files": files, "args": _args}
        Path(f"{collection_path}.{pid}").write_text(json.dumps(payload), encoding="utf-8")
    if _coverage is None:
        return
    _coverage.stop()
    _coverage.save()
    _coverage = None
