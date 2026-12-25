"""Pytest plugin that records which lines each test executes.

Impacta loads it with ``-p impacta.coverage_plugin`` and passes its settings
through environment variables. Lines run while a test executes are recorded
under a coverage *context* named after the test's node id. Lines run outside
any test are recorded under the empty context, and those run while a module of
the project is imported under a context naming it (see ``impacta.importing``).

A fixture with a wider scope than the function runs once, inside whichever
test needs it first. Its setup is recorded under a context of its own, and
each test lists the wider fixtures it uses, so that every one of them gets
those lines, not only the first.

It also records what pytest collected before anything was deselected, so
that Impacta knows which tests a run left out on purpose.
"""

from __future__ import annotations

import contextlib
import functools
import importlib
import importlib.machinery
import json
import os
import re
import sys
import threading
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

import coverage
import pytest

from impacta import touches
from impacta.coverage_child import with_plugin
from impacta.importing import IMPORT_CONTEXT, ImportReport
from impacta.installed import Copy, SourceFinder, find_copies, unmeasured, write_report
from impacta.recorder import Recorder, available, fork_measured, recorder_of
from impacta.touches import (
    CHILD_CONFIG,
    CHILD_PLUGIN,
    COVERAGE_PROCESS_CONFIG,
    COVERAGE_PROCESS_START,
    ENV_CONTEXT,
)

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
# Set when a run is of some of the tests only.
ENV_PARTIAL = "IMPACTA_PARTIAL"
# Coverage context of a wider fixture's setup. Node ids never start with "@".
FIXTURE_CONTEXT = "@fixture:"
# Set to "0" to leave child processes unmeasured (measure-children = false).
ENV_CHILDREN = "IMPACTA_MEASURE_CHILDREN"
# "ctrace" measures with coverage.py's C tracer even where sys.monitoring exists.
ENV_CORE = "IMPACTA_COVERAGE_CORE"
# Tells pytest-cov's own start-up hook, up to its version 6, to measure a child.
_PYTEST_COV_CHILD = "COV_CORE_DATAFILE"

_coverage: coverage.Coverage | None = None  # set while measuring
_recorder: Recorder | None = None  # what sees the lines, instead of coverage.py's tracer
_results: dict[str, dict[str, object]] = {}
_items: set[str] = set()  # every test collected, deselected or not
_files: dict[str, str] = {}  # test file -> "passed" or "failed" collection
_args: list[str] = []  # what pytest was asked to collect, as project node ids
_current = ""  # the context of the test being run
_rootpath: Path | None = None
_finished = False
_child_config = ""  # configuration file for child processes, while measuring
_sources: list[str] = []  # what is measured, resolved
_installed = SourceFinder(())  # copies of the project's code outside its source paths


def project_nodeid(nodeid: str, rootpath: Path | None = None) -> str:
    """``nodeid`` with its file relative to the project root instead of pytest's rootdir."""
    root = os.environ.get(ENV_ROOT)
    base = rootpath or _rootpath
    if not root or base is None:
        return nodeid
    file, sep, rest = nodeid.partition("::")
    relative = _relative_to(root, base, file)
    return nodeid if relative is None else f"{relative}{sep}{rest}"


@functools.cache  # asked several times for each test, of few files
def _relative_to(root: str, base: Path, file: str) -> str | None:
    try:
        return Path(os.path.relpath(base / file, root)).as_posix()
    except ValueError:  # another drive on Windows
        return None


def start() -> None:
    """Start measuring, if Impacta set this process up to. Safe to call twice."""
    global _coverage
    data_file = os.environ.get(ENV_DATA_FILE)
    if _coverage is not None or not data_file:
        return
    _take_over_from_parent_run()
    sources = [path for path in os.environ.get(ENV_SOURCES, "").split(os.pathsep) if path]
    _sources[:] = [str(Path(source).resolve()) for source in sources]
    sources += _add_installed_copies(Path(data_file), sources)
    _coverage = coverage.Coverage(
        data_file=data_file,
        # One data file per process, so pytest-xdist workers do not overwrite
        # each other. Impacta combines them after the run.
        data_suffix=True,
        source=sources or None,
        config_file=False,
        branch=False,
    )
    _coverage.set_option("run:core", "ctrace")
    # With pytest-xdist the main process runs no test, and has nothing to report.
    _coverage.set_option(
        "run:disable_warnings",
        ["no-data-collected", "module-not-imported", "module-not-measured"],
    )
    global _owner, _child_config, _root, _folder
    _owner = os.getpid()
    _folder = Path(data_file).parent
    _root = os.path.abspath(_project_root())
    _watch_files(Path(data_file))
    if os.environ.get(ENV_CHILDREN) != "0":
        _child_config = _write_child_config(Path(data_file), sources)
        touches.measuring_children = True
    if os.name == "nt" and not _fork_hook:
        _note_multiprocessing_children()
    if hasattr(os, "register_at_fork") and not _fork_hook:
        os.register_at_fork(
            before=_before_fork,
            after_in_child=_after_fork_in_child,
            after_in_parent=_after_fork_in_parent,
        )
        _fork_hook.append(True)
    _watch_imports()
    if not _requests_noted:
        _note_requested_fixtures()
        _requests_noted.append(True)
    _judge_files_outside_loop(_coverage)
    # Lines are recorded with ``sys.monitoring`` where there is one, instead of with
    # coverage.py, which stays, stopped, to say which files are measured.
    global _recorder
    _recorder = recorder_of(_coverage) if beside_others() else None
    if _recorder is None:
        _coverage.start()


def beside_others() -> bool:
    """Whether what the tests run can be recorded while something else measures it too.

    coverage.py's tracer, all there is on Python 3.11, is one to a process.
    """
    return os.environ.get(ENV_CORE) != "ctrace" and available()


def _add_installed_copies(data_file: Path, sources: Sequence[str]) -> list[str]:
    """Measure the copies of the project that ``pip install .`` made, too.

    Without ``-e`` the tests import those, not the files in the project: see
    ``impacta.installed``. Returns what to add to coverage.py's sources.
    """
    global _installed
    copies: list[Copy] = find_copies(sources, sys.path, _project_root()) if sources else []
    _installed = SourceFinder(copies)
    touches.use_copies(_installed)
    if copies:
        # Now, not only at the end: a process that never gets there leaves
        # coverage data all the same, and it could not be told what it is of.
        write_report(data_file.parent, copies)
    for copy in copies:
        _sources.extend(dict.fromkeys((copy.installed, os.path.realpath(copy.installed))))
    return [copy.module or copy.installed for copy in copies]


def _project_root() -> Path:
    return Path(os.environ.get(ENV_ROOT) or os.getcwd())


def _take_over_from_parent_run() -> None:
    """Stop the measurement an outer Impacta run started in this process.

    A test of an outer run that starts pytest with Impacta (as Impacta's own
    tests do) measures that process as its child. This run measures itself:
    the outer one gives way, and this run's children are this run's.
    """
    started = os.environ.get(COVERAGE_PROCESS_START, "")
    if Path(started).name != CHILD_CONFIG:
        return
    os.environ.pop(COVERAGE_PROCESS_START, None)
    os.environ.pop(ENV_CONTEXT, None)
    outer = coverage.Coverage.current()
    if outer is not None:
        with contextlib.suppress(Exception):
            outer.stop()
            outer.save()


def _write_child_config(data_file: Path, sources: Sequence[str]) -> str:
    """Write how child processes measure: into the run's data, under the test's context.

    A test that runs the project in a subprocess (a CLI, a server, a worker)
    exercises code the test's own process never runs. coverage.py measures a
    Python child when COVERAGE_PROCESS_START names a configuration file; this
    one sends the child's lines to the data files Impacta combines, under the
    context of the test that started it.
    """
    patches = ["_exit"]  # multiprocessing children leave through os._exit
    if os.name != "nt":
        patches += ["fork", "execv"]  # a fork of a fork, and exec, keep measuring
    run: dict[str, object] = {
        "data_file": _literal(str(data_file)),
        "parallel": True,
        "branch": False,
        # Not sys.monitoring: in a child it changes where pdb stops (pytest's own
        # debugger tests time out), and a child is measured for one test anyway.
        "core": "ctrace",
        "context": f"${{{ENV_CONTEXT}}}",
        "patch": patches,
        # Makes the save at exit safe from a SIGTERM arriving during it, and
        # notes the files the child touches.
        "plugins": [CHILD_PLUGIN],
        "disable_warnings": [
            "no-data-collected",
            "module-not-measured",
            "module-not-imported",
            "no-ctracer",
            "no-sysmon",
        ],
    }
    if os.name != "nt":
        run["sigterm"] = True  # servers stopped with terminate() still save
    if sources:
        run["source"] = [_literal(source) for source in sources]
    root = os.environ.get(ENV_ROOT) or os.getcwd()
    settings: dict[str, object] = {
        "root": root,
        "skip": list(_unwatched(data_file, root)),
        "folder": str(data_file.parent),
    }
    _child_settings.clear()
    _child_settings.update(settings, record=True, sources=list(sources))
    tables = {"run": run, CHILD_PLUGIN: settings}
    # A JSON string, list or boolean is written the same in TOML.
    text = "\n".join(
        f"[tool.coverage.{name}]\n" + "".join(f"{k} = {json.dumps(v)}\n" for k, v in table.items())
        for name, table in tables.items()
    )
    path = data_file.parent / CHILD_CONFIG
    path.write_text(text, encoding="utf-8")
    return str(path)


def _literal(path: str) -> str:
    """``path`` for coverage.py's configuration, which reads ``$NAME`` as a variable."""
    return path.replace("$", "$$")


def _switch(context: str) -> None:
    """Record what runs from now on under ``context``, in this process and its children."""
    touches.enter(context)
    if _coverage is None:
        return
    _measure(context)
    if not _child_config or os.getpid() != _owner:
        return
    # Only while a test or fixture runs: processes started between tests
    # (pytest-xdist's workers) are not measured this way.
    if not context:
        os.environ.pop(ENV_CONTEXT, None)
        _give_back()
        return
    if not _borrowed:
        _borrowed.update({name: os.environ.get(name) for name in _PROCESS_VARIABLES})
    os.environ[ENV_CONTEXT] = context
    shared = _shared_config(*_borrowed.values(), pytest_cov=bool(os.environ.get(_PYTEST_COV_CHILD)))
    if shared is None:
        os.environ[COVERAGE_PROCESS_START] = _child_config
    elif shared:
        os.environ[COVERAGE_PROCESS_CONFIG] = shared


_PROCESS_VARIABLES = (COVERAGE_PROCESS_START, COVERAGE_PROCESS_CONFIG)
_borrowed: dict[str, str | None] = {}  # what they held before the test, while it runs
_child_settings: dict[str, Any] = {}  # Impacta's plugin's, beside another measurement


def _give_back() -> None:
    """Leave the variables children are measured by as they were before the test."""
    for name, value in _borrowed.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    _borrowed.clear()


@functools.lru_cache(maxsize=8)
def _shared_config(started: str | None, config: str | None, *, pytest_cov: bool) -> str | None:
    """How children are measured when something else measures them too; None when nothing
    does, and empty when Impacta cannot join in.

    One configuration starts coverage.py in a child: the user's stays as it is
    (``patch = subprocess``, or their own COVERAGE_PROCESS_START), with Impacta's
    plugin in it, which records on its own. pytest-cov's hook, up to its version 6,
    needs no variable of these: the configuration is then one that measures nothing.
    """
    if started is None and config is None and not pytest_cov:
        return None
    try:
        from coverage.config import CoverageConfig

        if config is not None:
            theirs = CoverageConfig.deserialize(config)
        elif started is not None:
            theirs = coverage.Coverage(config_file=started).config
        else:
            nothing = coverage.Coverage(
                data_file=os.environ[ENV_DATA_FILE], data_suffix=True, config_file=False, omit=["*"]
            )
            nothing.set_option("run:core", "ctrace")
            theirs = nothing.config
        return with_plugin(theirs, _child_settings)
    except Exception:
        # Another coverage.py than the ones known: theirs is left alone, and a test
        # that starts Python is taken to run any code (``touches._is_measured``).
        return ""


def _measure(context: str) -> None:
    """Record the lines this process runs from now on under ``context``."""
    global _measuring
    if _coverage is None:
        return
    _measuring = context
    if _recorder is not None:
        _recorder.switch(context)
        return
    # Coverage writes what it holds to its database here, possibly while async
    # code imports a module.
    _outside_loop(_coverage.switch_context, context)


def _outside_loop(call: Any, *args: Any) -> Any:
    """``call(*args)`` as if no event loop were running in this thread.

    Tools that forbid blocking calls inside the loop (blockbuster) would make
    the measuring's own fail, and with them the test's code they happen under.
    """
    events = sys.modules.get("asyncio.events")
    # While asyncio itself is being imported, the module is there and still empty.
    running = getattr(events, "_get_running_loop", None)
    loop = running() if running is not None else None
    if events is None or loop is None:
        return call(*args)
    events._set_running_loop(None)
    try:
        return call(*args)
    finally:
        events._set_running_loop(loop)


def _judge_files_outside_loop(measuring: Any) -> None:
    """Let coverage.py look at each new file as if outside the event loop.

    The first time code of a file runs, coverage.py works out whether to
    measure it, from inside that code: its ``os.path.abspath`` asks for the
    working folder on Python 3.11 and 3.12.
    """
    judge = getattr(measuring, "_should_trace", None)
    if judge is not None:
        measuring._should_trace = functools.partial(_outside_loop, judge)


_owner = 0  # the process that started measuring
_measuring = ""  # the context lines are being recorded under
_imports = ImportReport()
_watching_imports: list[bool] = []
# The import system's own frames are left out of tracebacks and of what
# ``warnings.warn(stacklevel=2)`` counts, by file name: so must be these.
_root = ""  # the project's, as an absolute path
_IMPORT_FRAMES = "<frozen importlib._bootstrap_external>"


def _watch_imports() -> None:
    """Record what each project module runs on import under a context of its own.

    Modules are run by their loader: Python's for source files, or pytest's,
    which rewrites assertions. Import statements that find a module loaded are
    read from the source later; only names built at run time are noted here.
    """
    if _watching_imports:
        return
    _watching_imports.append(True)
    from _pytest.assertion.rewrite import AssertionRewritingHook

    for loader in (importlib.machinery.SourceFileLoader, AssertionRewritingHook):
        loader.exec_module = _recorded(loader.exec_module)  # type: ignore[method-assign]

    real_import = importlib.import_module

    @functools.wraps(real_import)
    def import_module(name: str, package: str | None = None) -> Any:
        module = real_import(name, package)
        path = _module_path(module)
        if path is not None:
            _imports.loads[_measuring].add(path)
        return module

    importlib.import_module = _as_import_frame(import_module)


def _recorded(real: Any) -> Any:
    @functools.wraps(real)
    def exec_module(self: Any, module: Any) -> Any:
        path = _module_path(module)
        if path is None:
            return real(self, module)
        _imports.names[path].add(module.__name__)
        _imports.loads[_measuring].add(path)
        if threading.current_thread() is not threading.main_thread():
            return real(self, module)  # the context belongs to what the main thread runs
        outer, importer = _measuring, touches.importing
        _measure(IMPORT_CONTEXT + path)
        touches.importing = path
        try:
            return real(self, module)
        finally:
            touches.importing = importer
            _measure(outer)

    return _as_import_frame(exec_module)


def _as_import_frame(function: Any) -> Any:
    function.__code__ = function.__code__.replace(co_filename=_IMPORT_FRAMES)
    return function


_THIRD_PARTY = re.compile(r"(^|/)(site|dist)-packages/")


def _module_path(module: Any) -> str | None:
    """Where a module of the project is, relative to its root; None for any other."""
    if _coverage is None or os.getpid() != _owner:
        return None
    file = getattr(module, "__file__", None)
    if not isinstance(file, str) or not file.endswith(".py"):
        return None
    try:
        path = touches.relative(file)
        if path is None and any(file.startswith(source + os.sep) for source in _sources):
            # Another package of the monorepo, beyond the project's root.
            path = _from_root(file)
    except Exception:  # the working folder is gone, say: never break an import
        return None
    return None if path is None or _THIRD_PARTY.search(path) else path


def _from_root(file: str) -> str:
    """``os.path.relpath`` from the project's root, by the names alone."""
    root, file = os.path.normpath(_root), os.path.normpath(file)
    common = os.path.commonpath([root, file])
    up = [".."] * len(Path(root).relative_to(common).parts)
    return "/".join([*up, *Path(file).relative_to(common).parts])


COLLECT_CONTEXT = "@collect:"


def _watch_files(data_file: Path) -> None:
    """Note the project files each test touches (see ``impacta.touches``)."""
    root = os.environ.get(ENV_ROOT) or os.getcwd()
    touches.watch(root, _unwatched(data_file, root), data_file.parent, owner=True)
    # Until the first test file is collected, what is read (a conftest.py at
    # the root reading settings while pytest starts) counts for every test.
    touches.enter(COLLECT_CONTEXT)


def _unwatched(data_file: Path, root: str) -> tuple[str, ...]:
    """The folders whose files are nobody's data: Impacta's store and git's."""
    store = data_file.resolve().parents[2]  # <store>/<pytest|coverage>/<run>/.coverage
    return (str(store), os.path.join(root, ".git"))


def _attach_touches() -> None:
    """Give each test what it touched: in its own run, its wider fixtures, its collection."""
    collected = {
        name.removeprefix(COLLECT_CONTEXT): touches.of(name)
        for name in touches.contexts()
        if name.startswith(COLLECT_CONTEXT)
    }
    cases = _files_of_cases(collected)
    for nodeid, entry in _results.items():
        found: touches.Touched = {}
        fixtures = entry.get("fixtures", ())
        touches.merge(found, touches.of(nodeid))
        if isinstance(fixtures, list | tuple):
            for name in fixtures:
                touches.merge(found, touches.of(f"{FIXTURE_CONTEXT}{name}"))
        # What a test file reads while it is collected counts for its tests. A
        # folder it lists then (cases to parametrize by) gives new cases for
        # new files, which run as new tests, and changes no existing one.
        for key, seen in collected.items():
            if not key or nodeid.startswith(f"{key}::") or nodeid.startswith(f"{key.rstrip('/')}/"):
                own = {k: v for k, v in seen.items() if k != touches.LIST}
                if owners := cases.get((key, nodeid.partition("[")[0])):
                    mine = touches.case_names(nodeid)
                    others = {path for path, case in owners.items() if case not in mine}
                    own |= {k: own.get(k, set()) - others for k in (touches.READ, touches.SEEN)}
                touches.merge(found, own)
        if found:
            entry["touched"] = {kind: sorted(paths) for kind, paths in sorted(found.items())}


def _files_of_cases(
    collected: dict[str, touches.Touched],
) -> dict[tuple[str, str], dict[str, str]]:
    """The files read while collecting that belong to one case of a test, with its name.

    pylint's test_functional is parametrized over the files of a folder, and reads the
    settings of each case to make it: ``match_class.rc`` is for the case ``match_class``
    alone. One such file may well serve every case; several, each named after its own, do not.
    """
    named: dict[str, set[str]] = {}
    for nodeid in _results:
        function, bracket, _ = nodeid.partition("[")
        if bracket:
            named.setdefault(function, set()).update(touches.case_names(nodeid))
    found = {}
    for function, names in named.items():
        file = function.partition("::")[0]
        seen = collected.get(file, {})
        paths = {*seen.get(touches.READ, ()), *seen.get(touches.SEEN, ())}
        owners = {path: stem for path in paths if (stem := touches.stem(path)) in names}
        if len(set(owners.values())) > 1:
            found[file, function] = owners
    return found


_fork_hook: list[bool] = []


# The fork being made, or made last: the process and how many it made. Parent and
# child both see it.
_fork = [0, 0]
_followed: Recorder | None = None  # in a forked child whose lines are kept
_folder: Path | None = None  # where the run leaves what it measured


def _fork_name() -> str:
    return "-".join(map(str, _fork))


def _before_fork() -> None:
    _fork[:] = [os.getpid(), _fork[1] + 1]
    recorder = _recorder or _followed
    if recorder is not None:
        recorder.forking()


def _after_fork_in_parent() -> None:
    if _followed is not None:
        _followed.forked(_fork_name())
    else:
        _note_fork(_fork_name())


def _note_fork(name: str = "") -> None:
    """Remember the project files loaded when the running test forked.

    A forked child whose lines could not be kept (see ``_after_fork_in_child``) may
    have run any of them: the test is taken to run every line of every project
    module it had loaded, so any change to them selects it. Wide for that test,
    never a miss. ``name`` is the fork's, to ask for its lines at the end.
    """
    if _coverage is None or os.getpid() != _owner or not _current:
        return
    roots = [Path(source) for source in _sources]
    entry = _results.setdefault(_current, {"outcome": "passed", "duration": 0.0})
    earlier = entry.get("forked")
    files = {str(file) for file in earlier} if isinstance(earlier, list) else set()
    for module in list(sys.modules.values()):
        file = getattr(module, "__file__", None)
        if not file or not file.endswith(".py"):
            continue
        path = Path(file)
        if any(path.is_relative_to(root) for root in roots):
            files.add(str(path))
    entry["forked"] = sorted(files)
    forks = entry.setdefault("forks", [])
    if isinstance(forks, list):
        forks.append(name)


def _note_multiprocessing_children() -> None:
    """On Windows, treat a test that starts a multiprocessing child like one that forks.

    Windows stops a pool's workers with TerminateProcess, which leaves them no
    moment to save what they measured: the test counts as running every line
    of the project modules it had loaded instead.
    """
    import multiprocessing.process

    original = multiprocessing.process.BaseProcess.start

    def start(self: Any) -> None:
        _note_fork()
        original(self)

    multiprocessing.process.BaseProcess.start = start  # type: ignore[method-assign]
    _fork_hook.append(True)


def _after_fork_in_child() -> None:
    """Measure on its own a process a test forked (multiprocessing with fork, os.fork).

    With ``sys.monitoring``, each line is on disk as soon as it runs: a pool may stop
    its workers with SIGTERM, and a child may become another program (pexpect), which
    is measured as any program a test starts.

    coverage.py cannot do that (Python 3.11). The child inherits its open SQLite
    connection to the parent's data file, and writing through it would corrupt that
    file; a file of its own would need a SIGTERM handler to be saved, and a pool could
    then wait forever for a worker. The measurement stops without saving, and what the
    child runs is not known.
    """
    global _coverage, _recorder, _followed
    if os.getpid() == _owner:
        return
    measuring, _coverage = _coverage, None
    recorder, _recorder = _recorder or _followed, None
    _followed = None
    if measuring is not None:
        with contextlib.suppress(Exception):
            measuring._auto_save = False  # the parent's data is not the child's to save
            measuring.stop()
    if recorder is None:
        return
    if _current and _folder is not None:
        with contextlib.suppress(OSError):
            recorder.follow_fork(_folder, _fork_name())
            _followed = recorder
            return
    recorder.abandon()


def _forks_measured(forks: object) -> bool:
    """Whether the lines of every process a test forked were kept."""
    return (
        isinstance(forks, list)
        and _folder is not None
        and all(fork_measured(_folder, name) for name in forks)
    )


@pytest.hookimpl(tryfirst=True)
def pytest_load_initial_conftests(early_config: pytest.Config) -> None:
    # Start before conftest files are imported, so their imports are measured too.
    if os.environ.get(ENV_DATA_FILE) and not beside_others():
        _leave_out_pytest_cov(early_config)
    start()


def beside_pytest_cov(config: pytest.Config) -> bool:
    options = config.known_args_namespace
    if getattr(options, "no_cov", False):
        return False
    # Its plugin is there once it has started, and has emptied a --cov without a value.
    return bool(getattr(options, "cov_source", None)) or config.pluginmanager.has_plugin("_cov")


def _leave_out_pytest_cov(config: pytest.Config) -> None:
    """Do as if ``--no-cov`` were given: of two tracers, one has to go, and the map is
    what this run is for. pytest-cov may have started already."""
    if not beside_pytest_cov(config):
        return
    config.known_args_namespace.no_cov = True
    controller = getattr(config.pluginmanager.get_plugin("_cov"), "cov_controller", None)
    if controller is not None:
        controller.cov.stop()
    _notes.append("pytest-cov is left out of this run: Python 3.11 can only measure once")


_notes: list[str] = []


def pytest_report_header(config: pytest.Config) -> list[str]:
    return [f"impacta: {note}" for note in _notes]


def report_on_some_tests(config: pytest.Config, *, none: bool = False) -> str:
    """Tell pytest-cov that this run is not of the whole suite; returns what to say of it.

    A few tests cover little of the project: with ``--cov-fail-under`` every selected
    run would fail, the more so the less there is to run. With no test at all there is
    nothing to report.
    """
    options: Any = getattr(config.pluginmanager.get_plugin("_cov"), "options", None)
    if options is None or not beside_pytest_cov(config):
        return ""
    said = "" if none else "the coverage report is of the selected tests only"
    if none:
        options.cov_report = {}
    if getattr(options, "cov_fail_under", None):
        options.cov_fail_under = None
        if said:
            said += "; --cov-fail-under is for full runs"
    return said


@pytest.hookimpl(trylast=True)  # pytest-cov's threshold is there by then
def pytest_sessionstart(session: pytest.Session) -> None:
    if os.environ.get(ENV_PARTIAL) and (said := report_on_some_tests(session.config)):
        _said.append(said)


_said: list[str] = []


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
    # Some plugins pass stand-ins without a node id (testmon, for the tests it skips).
    nodeids = (getattr(item, "nodeid", None) for item in items)
    _items.update(project_nodeid(nodeid) for nodeid in nodeids if isinstance(nodeid, str))


def pytest_collection_finish(session: pytest.Session) -> None:
    # The final list, not each item as collected: plugins replace items while
    # collecting (SQLAlchemy turns each test class into one per database).
    # Deselected tests still exist, so they were added above.
    _items.update(project_nodeid(item.nodeid) for item in session.items)


def cases_found(wanted: set[str], collected: Iterable[str]) -> set[str]:
    """``wanted``, with each case it guessed replaced by what pytest collected for it.

    A data file added for a test parametrized over data files is a new case:
    the map cannot know its id, so selection names the likeliest one,
    ``test_functional[bad_dunder_name_py39]``. When no test has that id, the
    cases of the function that name the file are taken instead, and when none
    does, the whole function: never fewer tests than it may need.
    """
    present = set(collected)
    guesses = [name for name in wanted if "[" in name and name not in present]
    if not guesses:
        return wanted
    by_function: dict[str, list[str]] = {}
    for nodeid in present:
        if "[" in nodeid:
            by_function.setdefault(nodeid.split("[", 1)[0], []).append(nodeid)
    found = set(wanted) - set(guesses)
    for guess in guesses:
        function, _, case = guess.partition("[")
        stem = case.rstrip("]")
        named = [
            nodeid
            for nodeid in by_function.get(function, ())
            if stem in re.split(r"[\[\]\-/\\.]+", nodeid.partition("[")[2].rstrip("]"))
        ]
        found |= set(named) if named else {function}
    return found


def selected(nodeid: str, wanted: set[str]) -> bool:
    """Whether a test is part of what ``wanted`` names: itself, a class, a file or a folder."""
    return Wanted(wanted).selects(nodeid)


class Wanted:
    """What a run was asked for, ready to be matched against every collected test.

    A test is part of an id that is itself, its parametrized function, its
    class, its file or a folder above the file.
    """

    def __init__(self, wanted: set[str]) -> None:
        self.ids = wanted
        paths = [name.rstrip("/") for name in wanted if "::" not in name]
        self.everything = any(name in (".", "") for name in paths)
        self.folders = set(paths)

    def selects(self, nodeid: str) -> bool:
        if self.everything or nodeid in self.ids or nodeid.split("[", 1)[0] in self.ids:
            return True
        file, _, rest = nodeid.partition("::")
        if file in self.ids:
            return True
        parts = rest.split("::")
        for index in range(1, len(parts)):
            if "::".join([file, *parts[:index]]) in self.ids:
                return True
        folders = file.split("/")
        return any("/".join(folders[:depth]) in self.folders for depth in range(1, len(folders)))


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
    wanted = cases_found(wanted, ids)
    asked = Wanted(wanted)
    for item, nodeid in zip(items, ids, strict=True):
        (keep if asked.selects(nodeid) else drop).append(item)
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


@pytest.hookimpl(trylast=True)  # after pytest-cov's report
def pytest_terminal_summary(terminalreporter: Any) -> None:
    report_missing(terminalreporter, _missing)
    for said in _said:
        terminalreporter.write_line(f"impacta: {said}")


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
def pytest_make_collect_report(collector: pytest.Collector) -> object:
    # A file read while a test file, a package or a folder is collected (data
    # loaded at import, a conftest.py reading its settings) counts for all its tests.
    if not isinstance(collector, pytest.File | pytest.Session) and type(collector).__name__ not in (
        "Package",
        "Dir",
    ):
        return (yield)
    outer = touches.enter(f"{COLLECT_CONTEXT}{project_nodeid(collector.nodeid)}")
    try:
        return (yield)
    finally:
        touches.enter(outer)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item: pytest.Item, nextitem: pytest.Item | None) -> object:
    global _current
    nodeid = project_nodeid(item.nodeid)
    result = _results.setdefault(nodeid, {"outcome": "passed", "duration": 0.0})
    _current = nodeid
    _switch(nodeid)
    try:
        return (yield)
    finally:
        result["fixtures"] = _with_requested(nodeid, _wider_fixtures(item))
        _current = ""
        _switch("")


@pytest.hookimpl(wrapper=True)
def pytest_fixture_setup(fixturedef: pytest.FixtureDef[object], request: object) -> object:
    if _coverage is None or fixturedef.scope == "function":
        return (yield)
    outer = touches.context  # another wider fixture's, when that one asked for this
    _switch(f"{FIXTURE_CONTEXT}{fixturedef.argname}")
    try:
        return (yield)
    finally:
        _switch(outer)


# The wider fixtures asked for while a test, or another wider fixture, ran:
# request.getfixturevalue("name") shows in no signature.
_asked_for: dict[str, set[str]] = {}
_requests_noted: list[bool] = []


def _note_requested_fixtures() -> None:
    """Note each wider fixture a test or fixture gets, set up now or found ready.

    And measure its teardown, which happens in the last test that needs it, for
    every test that uses it, as its setup is.
    """
    original = pytest.FixtureDef.execute
    original_finish = pytest.FixtureDef.finish

    @functools.wraps(original)
    def execute(self: Any, request: Any) -> Any:
        if _current and self.scope != "function":
            _asked_for.setdefault(touches.context, set()).add(self.argname)
        return original(self, request)

    @functools.wraps(original_finish)
    def finish(self: Any, request: Any) -> Any:
        if _coverage is None or self.scope == "function" or not getattr(self, "_finalizers", True):
            return original_finish(self, request)
        outer = touches.context
        _switch(f"{FIXTURE_CONTEXT}{self.argname}")
        try:
            return original_finish(self, request)
        finally:
            _switch(outer)

    pytest.FixtureDef.execute = execute  # type: ignore[method-assign]
    pytest.FixtureDef.finish = finish  # type: ignore[method-assign]


def _with_requested(nodeid: str, fixtures: Iterable[str]) -> list[str]:
    """``fixtures`` of a test, with those it asked for and those they asked for in turn."""
    found: set[str] = set()
    pending = {*fixtures, *_asked_for.get(nodeid, ())}
    while pending:
        name = pending.pop()
        found.add(name)
        pending |= _asked_for.get(f"{FIXTURE_CONTEXT}{name}", set()) - found
    return sorted(found)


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
    global _coverage, _recorder, _finished
    if _finished:
        return
    _finished = True
    pid = os.getpid()
    report_path = os.environ.get(ENV_REPORT)
    if report_path and _results:
        _attach_touches()
        for entry in _results.values():
            if _forks_measured(entry.pop("forks", None)):
                entry.pop("forked", None)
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
    if os.getpid() == _owner:
        os.environ.pop(ENV_CONTEXT, None)
        _give_back()
    if _coverage is None:
        return
    data_file = os.environ.get(ENV_DATA_FILE)
    if _recorder is not None:
        _recorder.stop()
        if data_file:
            _recorder.write(Path(data_file).parent)
        _recorder = None
    else:
        _coverage.stop()
        _coverage.save()
    if data_file and _imports.names:
        for path in _imports.names:
            if seen := touches.of(IMPORT_CONTEXT + path):
                touches.merge(_imports.touched[path], seen)
        _imports.write(Path(data_file).parent)
    missed = unmeasured(_installed, _project_root())
    if data_file and missed:
        write_report(Path(data_file).parent, _installed.copies, missed)
    _coverage = None
