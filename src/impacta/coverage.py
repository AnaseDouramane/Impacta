"""Run a project's tests while recording per-test coverage."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import warnings
from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import replace
from pathlib import Path

import coverage
from coverage.exceptions import CoverageWarning
from coverage.numbits import nums_to_numbits

from impacta import recorder, touches
from impacta.config import Config
from impacta.coverage_plugin import (
    ENV_CHILDREN,
    ENV_COLLECTION,
    ENV_DATA_FILE,
    ENV_PARTIAL,
    ENV_REPORT,
    ENV_ROOT,
    ENV_RUN_ONLY,
    ENV_SOURCES,
    FIXTURE_CONTEXT,
)
from impacta.importing import IMPORT_CONTEXT, ImportedCode, ImportReport, Layout
from impacta.importing import REPORT as IMPORT_REPORT
from impacta.imports import ImportStatement, parse_file
from impacta.installed import REPORT, SourceFinder, read_reports
from impacta.log import event, get_logger
from impacta.outlines import OUTLINES, worked_out_meanwhile
from impacta.recorder import union
from impacta.results import Collection, CoverageRun, CoverageRunError, TestResult
from impacta.store import CoverageSnapshot, StoreError

logger = get_logger("coverage")

_POLL_SECONDS = 0.2

# pytest exit codes that still produce usable coverage data.
_NO_TESTS = 5
_USABLE_EXIT_CODES = {0, 1, _NO_TESTS}  # all passed, some failed, no tests collected


def read_results(path: Path) -> dict[str, TestResult]:
    """Read the per-test results written by the pytest plugin.

    ``path`` is the base name; each pytest process writes ``<path>.<pid>``.
    """
    results: dict[str, TestResult] = {}
    for part in sorted(path.parent.glob(f"{path.name}.*")):
        try:
            raw = json.loads(part.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for nodeid, item in raw.items():
            # With pytest-xdist the controller sees each report too, without
            # the fixtures only the worker that ran the test knows.
            earlier = results.get(nodeid)
            fixtures = {str(name) for name in item.get("fixtures", ())}
            forked = {str(file) for file in item.get("forked", ())}
            touched: touches.Touched = {}
            touches.merge(touched, item.get("touched", {}))
            if earlier is not None:
                fixtures |= set(earlier.fixtures)
                forked |= set(earlier.forked)
                touches.merge(touched, earlier.touched)
            results[nodeid] = TestResult(
                outcome=str(item["outcome"]),
                duration=float(item["duration"]),
                message=str(item.get("message", "")) or (earlier.message if earlier else ""),
                fixtures=tuple(sorted(fixtures)),
                forked=tuple(sorted(forked)),
                touched={kind: tuple(sorted(paths)) for kind, paths in touched.items()},
            )
    children = touches.read_reports(path.parent)
    if children:  # what the processes the tests started, or forked, noted themselves
        for nodeid, result in results.items():
            more = [children.get(name) for name in _contexts(nodeid, result)]
            if any(more):
                whole: touches.Touched = {}
                for seen in (result.touched, *more):
                    touches.merge(whole, seen or {})
                results[nodeid] = replace(
                    result, touched={kind: tuple(sorted(paths)) for kind, paths in whole.items()}
                )
    return results


def _contexts(nodeid: str, result: TestResult) -> list[str]:
    return [nodeid, *(FIXTURE_CONTEXT + name for name in result.fixtures)]


def read_collection(path: Path) -> Collection | None:
    """Merge what each pytest process collected; None when none wrote it."""
    items: set[str] = set()
    files: dict[str, str] = {}
    args: list[str] = []
    found = False
    for part in sorted(path.parent.glob(f"{path.name}.*")):
        try:
            raw = json.loads(part.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        found = True
        items.update(str(item) for item in raw.get("items", ()))
        for file, outcome in raw.get("files", {}).items():
            files[str(file)] = _stronger(files.get(str(file)), str(outcome))
        args += [str(arg) for arg in raw.get("args", ()) if str(arg) not in args]
    if not found:
        return None
    return Collection(items=frozenset(items), files=files, args=tuple(args))


def _stronger(old: str | None, new: str) -> str:
    """Merge two processes' view of a file: a failure wins, then full collection."""
    order = {"failed": 3, "passed": 2, "partial": 1}
    return new if old is None or order.get(new, 0) > order.get(old, 0) else old


def _all_lines(path: Path) -> bytes | None:
    """Every line of a file, packed as numbits; None if it cannot be read."""
    try:
        count = len(path.read_bytes().splitlines()) or 1
    except OSError:
        return None
    return nums_to_numbits(range(1, count + 1))


def combine_data(work_dir: Path, data_file: Path) -> None:
    """Merge the per-process coverage files written during a run into ``data_file``."""
    parts = [str(part) for part in work_dir.glob(f"{data_file.name}.*")]
    if not parts:
        return
    combined = coverage.Coverage(data_file=str(data_file), config_file=False)
    with warnings.catch_warnings():
        # A child process killed while saving (a test that kills it on purpose)
        # leaves a file that is not coverage data: its lines are lost, nothing more.
        warnings.simplefilter("ignore", CoverageWarning)
        combined.combine(parts, keep=False)
    combined.save()
    for leftover in work_dir.glob(f"{data_file.name}.*"):
        leftover.unlink(missing_ok=True)  # the unreadable ones combine() kept


def run_with_coverage(
    config: Config,
    tests: Sequence[str] = (),
    *,
    python: str = sys.executable,
    pytest_args: Sequence[str] = (),
    timeout: float | None = None,
    cancel: threading.Event | None = None,
) -> CoverageRun:
    """Run pytest on ``tests`` (all tests when empty) and record per-test coverage.

    The run is stopped, and ``CoverageRunError`` raised, after ``timeout``
    seconds or as soon as ``cancel`` is set.
    """
    work_dir = session_dir(config.store_path / "coverage")
    data_file = work_dir / ".coverage"
    report_file = work_dir / "results.json"
    collection_file = work_dir / "collection.json"

    env = os.environ.copy()
    # Node ids are relative to the rootdir given below; an outer
    # ``pytest --impacta`` run must not make them relative to its project.
    env.pop(ENV_ROOT, None)
    env[ENV_DATA_FILE] = str(data_file)
    # Test code too: fixtures, helpers and conftest.py, so a change to them selects
    # the tests that ran it.
    measured = dict.fromkeys([*config.source_paths, *config.test_paths])
    env[ENV_SOURCES] = os.pathsep.join(str(config.root / path) for path in measured)
    env[ENV_CHILDREN] = "1" if config.measure_children else "0"
    env[ENV_REPORT] = str(report_file)
    env[ENV_COLLECTION] = str(collection_file)
    env.pop(ENV_RUN_ONLY, None)
    env[ENV_PARTIAL] = "1" if tests else ""
    targets = list(tests)
    if any("::" in test for test in tests):
        # Ask pytest for the files, and keep the tests in the plugin: see ENV_RUN_ONLY.
        only = work_dir / "run-only.json"
        only.write_text(json.dumps(sorted(tests)), encoding="utf-8")
        env[ENV_RUN_ONLY] = str(only)
        targets = sorted({test.split("::", 1)[0] for test in tests})
    command = [
        python,
        "-m",
        "pytest",
        "-p",
        "impacta.coverage_plugin",
        "-p",
        "no:cacheprovider",
        # Node ids are relative to pytest's rootdir. Without a pytest configuration
        # in the project, pytest can pick a parent directory instead, and the ids
        # would not match the paths Impacta works with.
        f"--rootdir={config.root}",
        *pytest_args,
        *targets,
    ]
    logger.info(event("running tests with coverage", tests=len(tests) or "all"))
    with worked_out_meanwhile(config.store_path / OUTLINES, config.root, measured):
        returncode, output = _run(command, config, env, timeout, cancel)
    if returncode not in _USABLE_EXIT_CODES:
        raise CoverageRunError(f"pytest exited with code {returncode}:\n{output[-2000:]}")
    collection = read_collection(collection_file)
    if collection is None and returncode != _NO_TESTS:
        # The plugin reports when pytest ends. Something ended the process first
        # (os._exit, as pytest-timeout does): what it did not reach is unknown.
        raise CoverageRunError(
            f"pytest stopped before the end of the run (code {returncode}):\n{output[-2000:]}"
        )
    combine_data(work_dir, data_file)
    return CoverageRun(
        data_file=data_file,
        returncode=returncode,
        output=output,
        results=read_results(report_file),
        collection=collection,
    )


def session_dir(base: Path) -> Path:
    """A work folder of this run's own under ``base``, so runs side by side never mix.

    Two runs on the same project at once (two terminals, an editor and an
    agent) would otherwise read each other's selection, results and coverage.
    Folders of runs that ended are removed; this run's folder stays until the
    next run, so its files can still be read once the tests are done.
    """
    try:
        base.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise StoreError(f"cannot write to {base.parent}: {exc.strerror}") from exc
    clear_work_dir(base)  # files of the shared folder older versions used
    mine = f"{os.getpid()}-{threading.get_ident()}"
    for entry in base.iterdir():
        owner = entry.name.split("-", 1)[0]
        if entry.is_dir() and entry.name != mine and owner.isdigit() and not _alive(int(owner)):
            shutil.rmtree(entry, ignore_errors=True)
    folder = base / mine
    folder.mkdir(exist_ok=True)
    clear_work_dir(folder)
    return folder


def _alive(pid: int) -> bool:
    if pid == os.getpid():
        return True
    if os.name == "nt":
        return True  # no safe way to ask without psutil; the folder just stays
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # exists, owned by someone else
    return True


def clear_work_dir(work_dir: Path) -> None:
    """Remove what an earlier run left: coverage parts, results and collections."""
    for leftover in [
        *work_dir.glob(".coverage*"),
        *work_dir.glob("results.json*"),
        *work_dir.glob("collection.json*"),
        *work_dir.glob("run-only.json"),
        *work_dir.glob(f"{REPORT}.*"),
        *work_dir.glob(f"{IMPORT_REPORT}.*"),
        *work_dir.glob(f"{touches.REPORT}.*"),
        *work_dir.glob(f"*{recorder.REPORT}.*"),
    ]:
        leftover.unlink()


def _run(
    command: list[str],
    config: Config,
    env: dict[str, str],
    timeout: float | None,
    cancel: threading.Event | None,
) -> tuple[int, str]:
    """Run ``command``, killing it on timeout or cancellation."""
    process = subprocess.Popen(
        command,
        cwd=config.root,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        try:
            output, _ = process.communicate(timeout=_POLL_SECONDS)
            return process.returncode, output
        except subprocess.TimeoutExpired:
            if cancel is not None and cancel.is_set():
                process.kill()
                process.communicate()
                raise CoverageRunError("test run cancelled") from None
            if deadline is not None and time.monotonic() > deadline:
                process.kill()
                process.communicate()
                raise CoverageRunError(f"test run timed out after {timeout:g}s") from None


# pytest options that run only part of the suite, or stop it early.
_NARROWING = {
    "-k",
    "-m",
    "-x",
    "--exitfirst",
    "--deselect",
    "--lf",
    "--last-failed",
    "--sw",
    "--stepwise",
    "--maxfail",
    "--ff",
    "--failed-first",
}
# Common options that take their value as the next argument.
_WITH_VALUE = {
    "-W",
    "-o",
    "-p",
    "-c",
    "-n",
    "-r",
    "--ignore",
    "--ignore-glob",
    "--rootdir",
    "--confcutdir",
    "--import-mode",
    "--tb",
    "--durations",
    "--timeout",
    "--dist",
    "--basetemp",
    "--log-level",
}


def runs_whole_suite(pytest_args: Sequence[str]) -> bool:
    """Whether a run with these extra pytest arguments collects and finishes every test.

    A test path or a node id narrows the run, and so do selection and early-exit
    options. Options that only exclude files (``--ignore``) define the suite. An
    argument this cannot place counts as narrowing.
    """
    expects_value = False
    for arg in pytest_args:
        if expects_value:
            expects_value = False
            continue
        if not arg.startswith("-"):
            return False
        option = arg.split("=", 1)[0]
        if option in _NARROWING or (len(arg) > 2 and arg[:2] in ("-k", "-m")):
            return False
        expects_value = option in _WITH_VALUE and "=" not in arg and len(arg) == len(option)
    return True


def read_coverage_data(
    data_file: Path,
    root: Path,
    results: Mapping[str, TestResult] | None = None,
    outside: Sequence[str] = (),
    layout: Layout | None = None,
    parse: Callable[[Path], Sequence[ImportStatement]] = parse_file,
) -> CoverageSnapshot:
    """Read a coverage.py data file and group executed lines by test and file.

    The setup of a wider-scoped fixture, recorded on its own, goes to every
    test that ``results`` says uses it.

    coverage.py keeps the lines of each file and context as *numbits*, a packed
    bit set, which is also how the map stores them. They are read straight
    from its SQLite file and kept packed: unpacking them, or asking
    coverage.py which contexts ran each line, takes gigabytes of memory on a
    suite of tens of thousands of tests.

    Lines run in an installed copy of the project count for its source file;
    every line of it does when the copy is not the same (``impacta.installed``).

    What a module ran on import goes to the tests that depend on it
    (``impacta.importing``); ``layout`` says which files are the library's own.
    """
    by_test: dict[str, dict[str, bytes]] = defaultdict(dict)
    fixtures: dict[str, dict[str, bytes]] = defaultdict(dict)
    import_time: dict[str, bytes] = {}
    importing: dict[str, dict[str, bytes]] = defaultdict(dict)
    root = root.resolve()
    # Packages of the same monorepo, beyond root: kept as ../ paths.
    beyond = [(root / folder).resolve() for folder in outside]
    copies, missed = read_reports(data_file.parent)
    finder = SourceFinder(copies)
    used: dict[str, str] = {}  # the copies something ran in
    installed: dict[str, tuple[str, str, str]] = {}  # measured path -> copy, source, project path
    every_line: dict[str, bytes | None] = {}
    other_content: dict[str, bool] = {}

    def in_project(measured: str) -> str | None:
        """The project path of a measured file; that of its source for an installed copy."""
        match = finder.find(measured) if finder else None
        path = Path(match[1] if match else measured).resolve()
        if match and not path.is_file():
            return None
        if path.is_relative_to(root):
            relative = path.relative_to(root).as_posix()
        elif any(path.is_relative_to(folder) for folder in beyond):
            relative = Path(os.path.relpath(path, root)).as_posix()
        else:
            return None
        if match:
            source = Path(os.path.relpath(match[0].source, root)).as_posix()
            installed[measured] = (match[0].installed, source, relative)
        return relative

    def ran(measured: str, bits: bytes) -> bytes:
        """The lines a measured file adds to its project path."""
        if measured not in installed:
            return bits
        copy, source, relative = installed[measured]
        used[copy] = source
        if measured not in other_content:
            other_content[measured] = not _same_content(Path(measured), root / relative)
        if not other_content[measured]:
            return bits
        if relative not in every_line:
            every_line[relative] = _all_lines(root / relative)
        return every_line[relative] or bits

    paths: dict[str, str | None] = {}
    for context, measured, packed in recorded_lines(data_file):
        if measured not in paths:
            paths[measured] = in_project(measured)
        relative = paths[measured]
        if relative is None:
            continue
        bits = ran(measured, packed)
        if context.startswith(IMPORT_CONTEXT):
            target = importing[context.removeprefix(IMPORT_CONTEXT)]
        elif context.startswith(FIXTURE_CONTEXT):
            target = fixtures[context.removeprefix(FIXTURE_CONTEXT)]
        elif context:
            target = by_test[context]
        else:
            target = import_time
        target[relative] = union(target.get(relative, b""), bits)
    layout = layout or Layout()
    report = ImportReport.read(data_file.parent)
    for path in report.names:
        # An empty __init__.py runs no line, but the tests did import it.
        import_time.setdefault(path, b"")
    imported = ImportedCode(
        root,
        report,
        importing,
        layout,
        packages=[s for s in layout.sources if (root / s / "__init__.py").is_file()],
        parse=parse,
    )
    for file, bits in imported.own().items():
        import_time[file] = union(import_time.get(file, b""), bits)
    # A module first imported inside a test or a fixture ran as part of it.
    for context in imported.contexts:
        ran_there = (
            fixtures[context.removeprefix(FIXTURE_CONTEXT)]
            if context.startswith(FIXTURE_CONTEXT)
            else by_test[context]
        )
        for loaded in imported.first_loaded(context):
            for file, bits in importing.get(loaded, {}).items():
                ran_there[file] = union(ran_there.get(file, b""), bits)
    for nodeid, result in (results or {}).items():
        contexts_used = [FIXTURE_CONTEXT + name for name in result.fixtures]
        for file, line_sets in imported.for_test(nodeid, contexts_used).items():
            for bits in line_sets:
                mine = by_test[nodeid].get(file)
                by_test[nodeid][file] = union(mine, bits) if mine is not None else bits
        for name in result.fixtures:
            for file, bits in fixtures.get(name, {}).items():
                mine = by_test[nodeid].get(file)
                by_test[nodeid][file] = union(mine, bits) if mine is not None else bits
        # A forked child is not measured: it may run any line of what was loaded.
        for measured in result.forked:
            relative = in_project(measured)
            if relative is None:
                continue
            ran(measured, b"")
            if relative not in every_line:
                every_line[relative] = _all_lines(root / relative)
            whole = every_line[relative]
            if whole is None:
                continue
            mine = by_test[nodeid].get(relative)
            by_test[nodeid][relative] = union(mine, whole) if mine is not None else whole
    return CoverageSnapshot(
        by_test={nodeid: dict(files) for nodeid, files in by_test.items()},
        import_time=dict(import_time),
        installed=used,
        unmeasured=missed,
        import_touched={module: report.touched.get(module, {}) for module in report.names},
    )


def recorded_lines(data_file: Path) -> Iterator[tuple[str, str, bytes]]:
    """Context, measured file and packed lines, from every process of a run.

    The test process records them itself (``impacta.recorder``) or, on Python
    3.11, with coverage.py, which always measures the child processes.
    """
    yield from recorder.read(data_file.parent)
    if not data_file.is_file():
        return
    # As a URI, with the characters that mean something in one (%, #, ?) quoted.
    connection = sqlite3.connect(f"{data_file.resolve().as_uri()}?mode=ro", uri=True)
    try:
        yield from connection.execute(
            "SELECT context.context, file.path, line_bits.numbits FROM line_bits"
            " JOIN file ON file.id = line_bits.file_id"
            " JOIN context ON context.id = line_bits.context_id"
        )
    except sqlite3.DatabaseError as exc:
        raise CoverageRunError(f"cannot read coverage data {data_file}: {exc}") from exc
    finally:
        connection.close()


def _same_content(a: Path, b: Path) -> bool:
    try:
        return a.read_bytes() == b.read_bytes()
    except OSError:
        return False
