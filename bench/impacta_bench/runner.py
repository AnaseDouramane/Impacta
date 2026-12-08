"""Replay one repository's commits."""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from impacta.config import Config
from impacta.coverage import TestResult, read_results, run_with_coverage
from impacta.coverage_plugin import ENV_REPORT
from impacta.git import changed_lines
from impacta.llm.client import LLMClient
from impacta.store import MAP_FILENAME, CoverageMap, read_coverage_data
from impacta_bench.env import DISABLE_TOOLS, RepoEnv, checkout
from impacta_bench.mutation import AnyMutant, Mutant, choose, combine, find_mutants
from impacta_bench.sampling import SampledCommit


@dataclass
class MapBuild:
    """The coverage map recorded at a commit's parent."""

    tests: int
    files: int
    seconds: float
    failing: set[str] = field(default_factory=set)


def bench_config(env: RepoEnv) -> Config:
    """Impacta settings for a benchmark repository; the map lives outside the work tree."""
    return Config(
        root=env.root,
        source_paths=env.spec.source_paths,
        test_paths=env.spec.test_paths,
        store_dir=env.store_dir,
    )


def build_parent_map(env: RepoEnv, commit: SampledCommit) -> MapBuild:
    """Check out the commit's parent and record the coverage map there."""
    checkout(env.root, commit.parent)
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
            read_coverage_data(run.data_file, env.root), env.root, run.results, complete=True
        )
        store.stamp(env.root)
    return MapBuild(
        tests=stats.tests,
        files=stats.files,
        seconds=time.perf_counter() - started,
        failing={nodeid for nodeid, r in run.results.items() if r.outcome == "failed"},
    )


@dataclass
class SuiteRun:
    """Outcome of running the whole suite once, without coverage."""

    results: dict[str, TestResult]
    seconds: float
    timed_out: bool = False

    @property
    def failing(self) -> set[str]:
        return {nodeid for nodeid, r in self.results.items() if r.outcome == "failed"}


def run_suite(env: RepoEnv) -> SuiteRun:
    """Run every test and record each one's outcome and duration."""
    with tempfile.TemporaryDirectory(prefix="impacta-bench-") as tmp:
        report = Path(tmp) / "results.json"
        environment = os.environ.copy()
        environment[ENV_REPORT] = str(report)
        command = [
            str(env.python),
            "-m",
            "pytest",
            "-q",
            "-p",
            "impacta.coverage_plugin",
            "-p",
            "no:cacheprovider",
            f"--rootdir={env.root}",
            *DISABLE_TOOLS,
            *env.spec.pytest_args,
            *env.spec.test_paths,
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
        return SuiteRun(read_results(report), time.perf_counter() - started)


def commit_mutants(
    env: RepoEnv,
    commit: SampledCommit,
    count: int,
    seed: int,
    *,
    multi: int = 0,
    multi_size: int = 3,
) -> list[AnyMutant]:
    """Mutants on the lines the commit added or changed in its source files.

    ``count`` single-line mutants, then up to ``multi`` mutants that combine
    ``multi_size`` of them on different lines.
    """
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


@dataclass
class GroundTruth:
    """What the full suite says about one mutant."""

    status: str  # "killed", "survived" or "timeout"
    killers: set[str]
    suite: SuiteRun


def ground_truth(
    env: RepoEnv, commit: SampledCommit, mutant: AnyMutant, baseline_failures: set[str]
) -> GroundTruth:
    """Apply the mutant on top of the commit and run the full suite.

    Tests that already fail without the mutant are not counted as killers.
    """
    checkout(env.root, commit.sha)
    mutant.apply_to(env.root)
    suite = run_suite(env)
    if suite.timed_out:
        return GroundTruth("timeout", set(), suite)
    killers = suite.failing - baseline_failures
    return GroundTruth("killed" if killers else "survived", killers, suite)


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
    error: str = ""  # set when the strategy could not select at all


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
    """Score a selection against the ground truth of a mutant."""
    all_tests = list(truth.suite.results)
    if full_suite:
        chosen = all_tests
    else:
        chosen = [n for n in all_tests if any(covers(s, n) for s in selected)]
    caught = full_suite or any(any(covers(s, k) for s in selected) for k in truth.killers)
    results = truth.suite.results
    return SelectionOutcome(
        strategy=name,
        caught=caught,
        selected_tests=len(chosen),
        full_suite=full_suite,
        seconds=seconds,
        selected_seconds=sum(results[n].duration for n in chosen),
        total_tests=len(all_tests),
        total_seconds=sum(r.duration for r in results.values()),
        selected=sorted(selected),
    )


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
