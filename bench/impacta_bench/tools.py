"""Other test selection tools, run on the same commits and mutants as Impacta.

Each tool runs as its users run it, as a pytest plugin, and its selection is
read from ``pytest --collect-only``: the tests it would run, without running
them. The ground truth then says whether those tests catch the mutant.

- pytest-testmon records which code each test runs, like Impacta's map, and
  selects the tests whose recorded code changed. Its database is built at the
  commit's parent, the same point where Impacta's map is built.
- pytest-picked runs the test files that git reports as changed.
"""

from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from impacta_bench.env import RepoEnv
from impacta_bench.runner import GroundTruth, SelectionOutcome, evaluate
from impacta_bench.sampling import SampledCommit

TESTMON_DATAFILE = "testmondata"


@dataclass
class ToolBuild:
    """The outcome of recording a tool's data at a commit's parent."""

    ok: bool
    seconds: float
    error: str = ""


def datafile_of_testmon(env: RepoEnv) -> Path:
    return (env.root / env.store_dir / TESTMON_DATAFILE).resolve()


def build_testmon(env: RepoEnv) -> ToolBuild:
    """Run the suite under testmon at the current checkout (the commit's parent)."""
    datafile = datafile_of_testmon(env)
    datafile.parent.mkdir(parents=True, exist_ok=True)
    for leftover in datafile.parent.glob(f"{TESTMON_DATAFILE}*"):
        leftover.unlink()
    started = time.perf_counter()
    result = _pytest(env, ["--testmon"], timeout=env.spec.timeout * 3)
    seconds = time.perf_counter() - started
    if result is None:
        return ToolBuild(False, seconds, "timed out")
    if not datafile.exists() or result.returncode not in (0, 1):
        return ToolBuild(False, seconds, _tail(result))
    return ToolBuild(True, seconds)


def select_with_testmon(env: RepoEnv, build: ToolBuild, truth: GroundTruth) -> SelectionOutcome:
    """The tests testmon would run on the mutated commit, with its parent's data."""
    if not build.ok:
        return _failed("testmon", truth, build.error)
    # --testmon-nocollect selects without updating the database, so every mutant
    # of the commit is compared with the same parent.
    return _collected("testmon", env, ["--testmon-nocollect"], truth)


def select_with_picked(env: RepoEnv, commit: SampledCommit, truth: GroundTruth) -> SelectionOutcome:
    """The test files pytest-picked would run for everything changed since the parent."""
    args = ["--picked", "--mode=branch", f"--parent-branch={commit.parent}"]
    # picked warns about its default branch even when given one; projects that turn
    # warnings into errors would stop there. Filters given last take precedence.
    last = ["-W", "ignore:Now:UserWarning"]
    return _collected("picked", env, args, truth, last)


def parse_collected(output: str, known: Iterable[str]) -> list[str]:
    """Node ids from ``pytest --collect-only -q`` output.

    Lines are matched against the suite's own node ids rather than parsed: a
    parametrized id can hold spaces, even at its end (``test_echo[cat ]``), and
    plugins print lines of their own.
    """
    known = set(known)
    return [line for line in output.splitlines() if line in known]


def _collected(
    name: str, env: RepoEnv, args: list[str], truth: GroundTruth, last: Sequence[str] = ()
) -> SelectionOutcome:
    started = time.perf_counter()
    # A test file that fails to import must not hide what the tool selects elsewhere.
    collect = ["--collect-only", "-q", "--continue-on-collection-errors", *args]
    result = _pytest(env, collect, timeout=env.spec.timeout, last=last)
    seconds = time.perf_counter() - started
    if result is None:
        return _failed(name, truth, "timed out")
    # 5 means nothing was selected, which is a valid answer; 1, that some files
    # failed to collect. Those files fail the tool's run too, so they count as run.
    if result.returncode not in (0, 1, 5):
        return _failed(name, truth, _tail(result))
    selected = parse_collected(result.stdout, truth.durations())
    selected += collection_errors(result.stdout)
    outcome = evaluate(name, selected, False, truth, seconds)
    return outcome


def collection_errors(output: str) -> list[str]:
    """Test files that ``pytest -q`` reports as failing to collect."""
    files = []
    for line in output.splitlines():
        if line.startswith("ERROR "):
            path = line.removeprefix("ERROR ").split(" - ", 1)[0].split("::", 1)[0].strip()
            if path.endswith(".py"):
                files.append(path)
    return files


def _failed(name: str, truth: GroundTruth, error: str) -> SelectionOutcome:
    outcome = evaluate(name, [], False, truth)
    outcome.error = error.splitlines()[-1][:300] if error else "failed"
    return outcome


def _pytest(
    env: RepoEnv, args: list[str], timeout: float, last: Sequence[str] = ()
) -> subprocess.CompletedProcess[str] | None:
    environment = os.environ.copy()
    environment["TESTMON_DATAFILE"] = str(datafile_of_testmon(env))
    command = [
        str(env.python),
        "-m",
        "pytest",
        "-p",
        "no:cacheprovider",
        f"--rootdir={env.root}",
        *args,
        *env.spec.pytest_args,
        *last,
        *env.spec.test_paths,
    ]
    try:
        return subprocess.run(
            command,
            cwd=env.root,
            env=environment,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None


def _tail(result: subprocess.CompletedProcess[str]) -> str:
    return (result.stdout + result.stderr).strip()[-1000:] or f"exit {result.returncode}"
