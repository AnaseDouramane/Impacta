"""Other test selection tools, run on the same commits and mutants as Impacta.

Each tool runs as its users run it, as a pytest plugin, and its selection is
read from ``pytest --collect-only``: the tests it would run, without running
them. The ground truth then says whether those tests catch the mutant.

- pytest-testmon records which code each test runs, like Impacta's map, and
  selects the tests whose recorded code changed. Its database is built at the
  commit's parent, the same point where Impacta's map is built.
- pytest-picked runs the test files that git reports as changed.
- pytest-impacted follows imports from the changed files to the test files
  that reach them, through an AST dependency graph. It is given every change
  since the parent, committed or not.
- pytest-incremental also follows imports, from the files modified since its
  last successful run, recorded at the commit's parent like testmon's data.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from impacta_bench.env import RepoEnv, git
from impacta_bench.runner import GroundTruth, SelectionOutcome, evaluate
from impacta_bench.sampling import SampledCommit

TESTMON_DATAFILE = "testmondata"
# pytest-incremental keeps its state in the project root, where a checkout's
# clean would remove it: it is kept aside between runs.
INCREMENTAL_FILES = (".pytest-incremental", "deps.json")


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


@dataclass
class ToolBuilds:
    """What the tools that keep state recorded at the map's commit."""

    testmon: ToolBuild
    incremental: ToolBuild
    which: str = "all"

    def to_record(self) -> dict[str, dict[str, object]]:
        return {
            name: {"ok": build.ok, "seconds": round(build.seconds, 3)}
            for name, build in (("testmon", self.testmon), ("incremental", self.incremental))
        }


SKIPPED = "not compared in this run"


def build_tools(env: RepoEnv, which: str = "all") -> ToolBuilds:
    """Record the stateful tools' data at the current checkout.

    ``which`` is "all", "testmon" (testmon only) or "none": on suites that take
    minutes, comparing fewer tools saves a full run per tool and commit.
    """
    testmon = build_testmon(env) if which in ("all", "testmon") else ToolBuild(False, 0.0, SKIPPED)
    incremental = build_incremental(env) if which == "all" else ToolBuild(False, 0.0, SKIPPED)
    return ToolBuilds(testmon, incremental, which)


def incremental_paths(env: RepoEnv) -> list[str]:
    """pytest-incremental watches packages; the tests must be watched too, or it fails."""
    paths = dict.fromkeys([*env.spec.source_paths, *env.spec.test_paths])
    return [f"--inc-path={path}" for path in paths]


def _incremental_store(env: RepoEnv) -> Path:
    return (env.root / env.store_dir / "incremental").resolve()


def build_incremental(env: RepoEnv) -> ToolBuild:
    """Run the suite under pytest-incremental at the current checkout, and keep its state."""
    store = _incremental_store(env)
    store.mkdir(parents=True, exist_ok=True)
    for name in INCREMENTAL_FILES:
        (env.root / name).unlink(missing_ok=True)
        (store / name).unlink(missing_ok=True)
    started = time.perf_counter()
    result = _pytest(env, ["--inc", *incremental_paths(env)], timeout=env.spec.timeout * 3)
    seconds = time.perf_counter() - started
    if result is None:
        return ToolBuild(False, seconds, "timed out")
    if not (env.root / INCREMENTAL_FILES[0]).exists() or result.returncode not in (0, 1):
        return ToolBuild(False, seconds, _tail(result))
    for name in INCREMENTAL_FILES:
        if (env.root / name).exists():
            (env.root / name).replace(store / name)
    return ToolBuild(True, seconds)


def select_with_incremental(
    env: RepoEnv, build: ToolBuild, truth: GroundTruth, *, keep: bool = False
) -> SelectionOutcome:
    """The tests pytest-incremental would run, from the state its last run left.

    ``keep`` leaves the state where a later run updates it (the chain); otherwise
    every mutant is compared with the same recorded state.
    """
    if not build.ok:
        return _failed("incremental", truth, build.error)
    store = _incremental_store(env)
    for name in INCREMENTAL_FILES:
        if (store / name).exists():
            shutil.copy2(store / name, env.root / name)
    try:
        return _collected("incremental", env, ["--inc", *incremental_paths(env)], truth)
    finally:
        if not keep:
            for name in INCREMENTAL_FILES:
                (env.root / name).unlink(missing_ok=True)


def update_incremental(env: RepoEnv) -> ToolBuild:
    """One run of ``pytest --inc``: the tests it finds outdated run, and its state moves on."""
    store = _incremental_store(env)
    for name in INCREMENTAL_FILES:
        if (store / name).exists():
            shutil.copy2(store / name, env.root / name)
    started = time.perf_counter()
    result = _pytest(env, ["--inc", *incremental_paths(env)], timeout=env.spec.timeout * 3)
    seconds = time.perf_counter() - started
    for name in INCREMENTAL_FILES:
        if (env.root / name).exists():
            (env.root / name).replace(store / name)
    if result is None:
        return ToolBuild(False, seconds, "timed out")
    return ToolBuild(
        result.returncode in (0, 1, 5),
        seconds,
        "" if result.returncode in (0, 1, 5) else _tail(result),
    )


def impacted_module(env: RepoEnv) -> str | None:
    """The package pytest-impacted analyses: a source path, or the package inside it."""
    for path in env.spec.source_paths:
        folder = env.root / path
        if (folder / "__init__.py").is_file():
            return path
        packages = (
            sorted(child.name for child in folder.iterdir() if (child / "__init__.py").is_file())
            if folder.is_dir()
            else []
        )
        if packages:
            return f"{path.rstrip('/')}/{packages[0]}"
    return None


def select_with_impacted(
    env: RepoEnv, commit: SampledCommit | None, truth: GroundTruth
) -> SelectionOutcome:
    """The tests pytest-impacted would run for every change since ``commit``'s parent.

    Its branch mode leaves out uncommitted work, so the checkout is moved to the
    parent with ``git reset --soft``: the commit's changes and the mutant are
    then all uncommitted, which its unstaged mode sees. With no commit (the chain),
    only the uncommitted changes count.
    """
    module = impacted_module(env)
    if module is None:
        return _failed("impacted", truth, "no package found to analyse")
    args = [
        "--impacted",
        f"--impacted-module={module}",
        "--impacted-git-mode=unstaged",
        *[f"--impacted-tests-dir={path}" for path in env.spec.test_paths[:1]],
    ]
    moved = commit is not None and commit.parent != commit.sha
    if moved:
        git(env.root, "reset", "--quiet", "--soft", commit.parent)  # type: ignore[union-attr]
    try:
        return _collected("impacted", env, args, truth)
    finally:
        if moved:
            git(env.root, "reset", "--quiet", "--soft", commit.sha)  # type: ignore[union-attr]


def select_with_picked(
    env: RepoEnv, commit: SampledCommit | None, truth: GroundTruth
) -> SelectionOutcome:
    """The test files pytest-picked would run for everything changed since the parent.

    With no commit (the chain), only the uncommitted changes count.
    """
    if commit is None:
        args = ["--picked", "--mode=unstaged"]
    else:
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


# Each tool's pytest plugin, so that the others can be kept out of its runs.
PLUGINS = {
    "testmon": "testmon",
    "picked": "picked",
    "impacted": "impacted",
    "incremental": "pytest_incremental",
}


def _only(args: Sequence[str]) -> list[str]:
    """``-p no:`` for every other tool's plugin than the one ``args`` turn on."""
    flags = {
        "testmon": "--testmon",
        "picked": "--picked",
        "impacted": "--impacted",
        "incremental": "--inc",
    }
    active = {name for name, flag in flags.items() if any(a.split("=")[0] == flag for a in args)}
    off: list[str] = []
    for name, plugin in PLUGINS.items():
        if name not in active:
            off += ["-p", f"no:{plugin}"]
    return off


def _pytest(
    env: RepoEnv,
    args: list[str],
    timeout: float,
    last: Sequence[str] = (),
    extra_env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str] | None:
    environment = os.environ.copy()
    environment["TESTMON_DATAFILE"] = str(datafile_of_testmon(env))
    environment.update(extra_env or {})
    command = [
        str(env.python),
        "-m",
        "pytest",
        "-p",
        "no:cacheprovider",
        f"--rootdir={env.root}",
        *_only(args),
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
