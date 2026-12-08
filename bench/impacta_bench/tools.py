"""Other test selection tools, run on the same commits and mutants as Impacta.

Each tool runs as its users run it, as a pytest plugin, and its selection is
read from ``pytest --collect-only``: the tests it would run, without running
them. The ground truth then says whether those tests catch the mutant.

- pytest-testmon records which code each test runs, like Impacta's map, and
  selects the tests whose recorded code changed. Its database is built at the
  commit's parent, the same point where Impacta's map is built.
"""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from impacta_bench.env import RepoEnv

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


def _pytest(
    env: RepoEnv, args: list[str], timeout: float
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
