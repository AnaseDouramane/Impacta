"""Replay one repository's commits."""

from __future__ import annotations

import contextlib
import os
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from impacta.config import Config, pytest_norecursedirs, pytest_python_files
from impacta.coverage import read_collection, read_results, run_with_coverage
from impacta.coverage_plugin import ENV_COLLECTION, ENV_REPORT
from impacta.environment import ProbeError, probe, project_name
from impacta.git import changed_lines
from impacta.languages import language_for
from impacta.llm.client import LLMClient
from impacta.results import TestResult
from impacta.store import MAP_FILENAME, CoverageMap
from impacta_bench.env import DISABLE_TOOLS, BenchError, RepoEnv, checkout, git
from impacta_bench.mutation import (
    AnyMutant,
    Change,
    Mutant,
    choose,
    combine,
    find_deletions,
    find_mutants,
    outside_tests,
)
from impacta_bench.sampling import SampledCommit


@dataclass
class MapBuild:
    """The coverage map recorded at a commit's parent, or further back."""

    tests: int
    files: int
    seconds: float
    failing: set[str] = field(default_factory=set)
    commit: str = ""  # where the map was recorded
    age: int = 0  # commits between the map and the commit's parent


class StaleMapError(RuntimeError):
    """Raised when history does not go back far enough for an older map."""


def map_commit(env: RepoEnv, commit: SampledCommit, age: int) -> str:
    """The commit ``age`` first parents behind the commit's parent."""
    if age == 0:
        return commit.parent
    try:
        return git(env.root, "rev-parse", "--verify", f"{commit.parent}~{age}^{{commit}}").strip()
    except BenchError as exc:
        raise StaleMapError(f"no commit {age} behind {commit.parent[:10]}") from exc


def bench_config(env: RepoEnv) -> Config:
    """Impacta settings for a benchmark repository; the map lives outside the work tree."""
    return Config(
        root=env.root,
        source_paths=env.spec.source_paths,
        test_paths=env.spec.test_paths,
        store_dir=env.store_dir,
        skip_dirs=pytest_norecursedirs(env.root),  # as load_config reads them
        test_files=pytest_python_files(env.root),
    )


def build_parent_map(env: RepoEnv, commit: SampledCommit, age: int = 0) -> MapBuild:
    """Record the coverage map at the commit's parent, or ``age`` commits before it.

    An older map is what a developer has when the map was built a while ago:
    the base of the comparison stays the parent, the map lags behind.
    """
    where = map_commit(env, commit, age)
    checkout(env.root, where)
    config = bench_config(env)
    for leftover in config.store_path.glob(f"{MAP_FILENAME}*"):
        leftover.unlink()
    started = time.perf_counter()
    run = run_with_coverage(
        config,
        list(env.spec.test_paths),
        python=str(env.python),
        pytest_args=[*DISABLE_TOOLS, *env.spec.pytest_args],
    )
    with CoverageMap.open(config) as store:
        stats = store.replace_all(
            language_for(config).read_coverage(run, config),
            env.root,
            run.results,
            complete=True,
        )
        store.stamp(env.root)
        # As a run of pytest --impacta does: later selections compare installs with it.
        with contextlib.suppress(ProbeError):
            store.set_environment(probe(str(env.python), project_name(env.root)))
    return MapBuild(
        tests=stats.tests,
        files=stats.files,
        seconds=time.perf_counter() - started,
        failing={nodeid for nodeid, r in run.results.items() if r.outcome == "failed"},
        commit=where,
        age=age,
    )


@dataclass
class SuiteRun:
    """Outcome of running the whole suite once, without coverage."""

    results: dict[str, TestResult]
    seconds: float
    timed_out: bool = False
    # Tests collected that never ran: the session stopped before reaching them.
    unreached: set[str] = field(default_factory=set)

    @property
    def failing(self) -> set[str]:
        return {nodeid for nodeid, r in self.results.items() if r.outcome == "failed"}


def run_suite(env: RepoEnv, tests: list[str] | None = None) -> SuiteRun:
    """Run every test, or only ``tests``, and record each one's outcome and duration."""
    with tempfile.TemporaryDirectory(prefix="impacta-bench-") as tmp:
        report = Path(tmp) / "results.json"
        collected = Path(tmp) / "collection.json"
        # Nothing from an Impacta run this one may be nested in (its own tests).
        environment = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("IMPACTA_") and key != "COVERAGE_PROCESS_START"
        }
        environment[ENV_REPORT] = str(report)
        environment[ENV_COLLECTION] = str(collected)
        command = [
            str(env.python),
            "-m",
            "pytest",
            "-q",
            "-p",
            "impacta.coverage_plugin",
            "-p",
            "no:cacheprovider",
            # A change that breaks one test file must not stop the others from running.
            "--continue-on-collection-errors",
            f"--rootdir={env.root}",
            *DISABLE_TOOLS,
            *env.spec.pytest_args,
            *(tests if tests is not None else env.spec.test_paths),
        ]
        started = time.perf_counter()
        try:
            subprocess.run(
                command,
                cwd=env.root,
                env=environment,
                capture_output=True,
                text=True,
                timeout=env.spec.timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return SuiteRun({}, time.perf_counter() - started, timed_out=True)
        seconds = time.perf_counter() - started
        results = read_results(report)
        collection = read_collection(collected)
        items = set(collection.items) if collection is not None else set()
        return SuiteRun(results, seconds, unreached=items - set(results))


def commit_mutants(
    env: RepoEnv,
    commit: SampledCommit,
    count: int,
    seed: int,
    *,
    multi: int = 0,
    multi_size: int = 3,
    scope: str = "source",
) -> list[AnyMutant]:
    """Mutants on the lines the commit added or changed in its source files.

    ``count`` single-line mutants, then up to ``multi`` mutants that combine
    ``multi_size`` of them on different lines. With ``scope="tests"`` the
    mutants go instead into the test side, outside the tests (see
    ``test_side_mutants``), and none are combined.
    """
    if scope == "tests":
        return list(test_side_mutants(env, commit, count, seed))
    if scope == "data":
        return list(data_mutants(env, commit, count, seed))
    checkout(env.root, commit.sha)
    candidates: list[Mutant] = []
    for change in changed_lines(env.root, commit.parent, commit.sha):
        path = change.new_path
        if path is None or path not in commit.source_files:
            continue
        source = (env.root / path).read_text(encoding="utf-8")
        candidates.extend(find_mutants(source, path, change.new_lines))
    singles: list[AnyMutant] = list(choose(candidates, count, seed))
    return singles + list(combine(candidates, multi_size, multi, seed))


def test_side_mutants(env: RepoEnv, commit: SampledCommit, count: int, seed: int) -> list[Mutant]:
    """Mutants in test code that is not a test: fixtures, helpers, conftest.py, setup.

    Every Python file under the test paths counts, not only those the commit
    changed: such code is edited rarely, but a slip in it reaches many tests.
    Statements may be deleted as well as changed.
    """
    checkout(env.root, commit.sha)
    candidates: list[Mutant] = []
    for directory in env.spec.test_paths:
        for file in sorted((env.root / directory).rglob("*.py")):
            relative = file.relative_to(env.root)
            if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
                continue
            try:
                source = file.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            path = relative.as_posix()
            lines = outside_tests(source)
            candidates.extend(find_mutants(source, path, lines))
            candidates.extend(find_deletions(source, path, lines))
    return choose(candidates, count, seed)


# Files tests read as data: documents, expected outputs, fixtures, templates.
DATA_SUFFIXES = frozenset(
    {
        ".rst",
        ".txt",
        ".md",
        ".html",
        ".xml",
        ".json",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
        ".csv",
        ".j2",
        ".jinja",
        ".tmpl",
        ".po",
        ".css",
        ".js",
    }
)


def data_mutants(env: RepoEnv, commit: SampledCommit, count: int, seed: int) -> list[Mutant]:
    """Blank one line of a data file under the test paths: a document, an expected output.

    Coverage cannot see these files: tests read them, they do not run them.
    """
    checkout(env.root, commit.sha)
    candidates: list[Mutant] = []
    for directory in env.spec.test_paths:
        for file in sorted((env.root / directory).rglob("*")):
            relative = file.relative_to(env.root)
            if file.suffix.lower() not in DATA_SUFFIXES or not file.is_file():
                continue
            if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
                continue
            if file.stat().st_size > 200_000:
                continue
            try:
                text = file.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            for number, line in enumerate(text.splitlines(), 1):
                if line.strip():
                    candidates.append(
                        Mutant(
                            path=relative.as_posix(),
                            line=number,
                            start=0,
                            end=len(line.encode("utf-8")),
                            operator="blank-line",
                            original=line,
                            replacement="",
                        )
                    )
    return choose(candidates, count, seed)


def _base(nodeid: str) -> str:
    """A test id without its parameter id."""
    return nodeid.split("[", 1)[0]


@dataclass
class GroundTruth:
    """What the full suite says about one mutant."""

    status: str  # "killed", "survived" or "timeout"
    killers: set[str]
    suite: SuiteRun
    baseline: SuiteRun | None = None  # the suite without the change, when known
    flaky: set[str] = field(default_factory=set)  # failures not confirmed by a rerun

    def broken_files(self) -> set[str]:
        """Files with a killer that no longer collect: none of their tests ran."""
        collected = [*self.suite.results, *self.suite.unreached]
        ran = {nodeid.split("::", 1)[0] for nodeid in collected}
        return {k.split("::", 1)[0] for k in self.killers} - ran

    def durations(self) -> dict[str, float]:
        """Every test of the suite and how long it takes.

        Tests that could not run with the change (their file no longer
        imports) keep their duration from the baseline.
        """
        before = self.baseline.results if self.baseline else {}
        durations = {nodeid: result.duration for nodeid, result in before.items()}
        durations.update((n, r.duration) for n, r in self.suite.results.items())
        return durations


def ground_truth(
    env: RepoEnv,
    commit: SampledCommit,
    mutant: Change,
    baseline_failures: set[str],
    *,
    baseline: SuiteRun | None = None,
    confirm: bool = True,
) -> GroundTruth:
    """Apply the mutant on top of the commit and run the full suite.

    Tests that already fail without the mutant are not counted as killers,
    nor, with ``confirm``, failing tests that a second run with the mutant and
    one without it show to be flaky.
    Given the ``baseline`` run, a test that passed there and no longer runs
    counts as a killer: its file failed to import, which running it shows. One
    the session collected but stopped before reaching does not.
    """
    checkout(env.root, commit.sha)
    mutant.apply_to(env.root)
    suite = run_suite(env)
    if suite.timed_out:
        return GroundTruth("timeout", set(), suite, baseline)
    failing = set(suite.failing) - baseline_failures
    flaky: set[str] = set()
    if failing and confirm:
        flaky = _unconfirmed(env, commit, mutant, failing)
        failing -= flaky
    if baseline is not None:
        # A test that passed and no longer runs, because its file no longer
        # imports. One whose name merely changed (a parameter id with the time
        # in it) still runs under its base name, and does not count. Nor does
        # one that was collected and never reached, because the change made the
        # session stop early: nothing says it would fail.
        ran = {_base(n) for n in [*suite.results, *suite.unreached]}
        passed = {n for n, r in baseline.results.items() if r.outcome == "passed"}
        failing |= {n for n in passed - set(suite.results) if _base(n) not in ran}
    killers = failing - baseline_failures
    return GroundTruth("killed" if killers else "survived", killers, suite, baseline, flaky)


def _unconfirmed(
    env: RepoEnv, commit: SampledCommit, mutant: Change, failing: set[str]
) -> set[str]:
    """Failing tests that are flaky: they pass again with the change, or fail without it.

    Leaves the change applied, as it found it.
    """
    tests = sorted(failing)
    again = run_suite(env, tests)
    checkout(env.root, commit.sha)
    clean = run_suite(env, tests)
    mutant.apply_to(env.root)
    if again.timed_out or clean.timed_out:
        return set()

    def outcome(run: SuiteRun, nodeid: str) -> str:
        result = run.results.get(nodeid)
        return result.outcome if result else "missing"

    return {
        nodeid
        for nodeid in tests
        if outcome(again, nodeid) != "failed" or outcome(clean, nodeid) == "failed"
    }


@dataclass
class SelectionOutcome:
    """What a selection strategy picked for one mutant, and whether that was enough."""

    strategy: str
    caught: bool
    selected_tests: int  # individual tests, after expanding whole files
    full_suite: bool
    seconds: float  # time spent choosing
    selected_seconds: float = 0.0  # time the chosen tests take to run
    total_tests: int = 0
    total_seconds: float = 0.0
    selected: list[str] = field(default_factory=list)
    fallback_files: dict[str, str] = field(default_factory=dict)
    first_failure_seconds: float | None = None  # testing time until a killer has run
    error: str = ""  # set when the strategy could not select at all
    # Tests the mutant makes fail that the selection leaves out. ``caught``
    # asks for one failing test; this asks for every one of them.
    killers_missed: int = 0


def covers(selected: str, nodeid: str) -> bool:
    """Whether a selected node id (a file or a test) includes ``nodeid``."""
    return (
        nodeid == selected
        or nodeid.startswith(f"{selected}::")
        or nodeid.startswith(f"{selected}[")
    )


def evaluate(
    name: str, selected: list[str], full_suite: bool, truth: GroundTruth, seconds: float = 0.0
) -> SelectionOutcome:
    """Score a selection against the ground truth of a mutant.

    ``selected`` is in the order the strategy would run it; the time to the
    first failure assumes that order, and the suite's own order within each
    selected file or test.
    """
    durations = truth.durations()
    all_tests = list(durations)
    if full_suite:
        chosen = all_tests
    else:
        chosen = [n for n in all_tests if any(covers(s, n) for s in selected)]
    caught = full_suite or any(any(covers(s, k) for s in selected) for k in truth.killers)
    # Running any test of a file that no longer imports shows the error.
    broken = truth.broken_files()
    if not caught:
        caught = any(s.split("::", 1)[0] in broken for s in selected)
    selected_files = {s.split("::", 1)[0] for s in selected}
    killers_missed = (
        0
        if full_suite
        else sum(
            1
            for k in truth.killers
            if not any(covers(s, k) for s in selected)
            and not (k.split("::", 1)[0] in broken and k.split("::", 1)[0] in selected_files)
        )
    )
    return SelectionOutcome(
        strategy=name,
        caught=caught,
        selected_tests=len(chosen),
        full_suite=full_suite,
        seconds=seconds,
        selected_seconds=sum(durations[n] for n in chosen),
        total_tests=len(all_tests),
        total_seconds=sum(durations.values()),
        selected=sorted(selected),
        first_failure_seconds=first_failure(
            all_tests if full_suite else selected, durations, truth.killers
        ),
        killers_missed=killers_missed,
    )


def first_failure(order: list[str], durations: dict[str, float], killers: set[str]) -> float | None:
    """Seconds of testing before the first failing test finishes, or None if none fails.

    Each entry of ``order`` is a test or a whole file; a file runs its tests
    in the suite's order. A test listed twice runs once.
    """
    elapsed = 0.0
    seen: set[str] = set()
    for entry in order:
        for nodeid in durations:
            if nodeid in seen or not covers(entry, nodeid):
                continue
            seen.add(nodeid)
            elapsed += durations[nodeid]
            if nodeid in killers:
                return elapsed
    return None


def impacta_selection(
    env: RepoEnv,
    commit: SampledCommit,
    truth: GroundTruth,
    *,
    use_map: bool = True,
    llm: LLMClient | None = None,
) -> SelectionOutcome:
    """Ask Impacta which tests to run for the mutated working tree.

    The working tree holds the commit plus the mutant; the map was recorded
    at the commit's parent, which is also the base of the comparison.
    """
    from impacta.engine import select

    started = time.perf_counter()
    selection = select(bench_config(env), base=commit.parent, use_map=use_map, llm=llm)
    elapsed = time.perf_counter() - started
    name = "impacta" if use_map else "impacta-static"
    outcome = evaluate(
        f"{name}+llm" if llm is not None else name,
        selection.nodeids,
        selection.needs_full_suite,
        truth,
        elapsed,
    )
    outcome.fallback_files = dict(selection.fallback_files)
    return outcome
