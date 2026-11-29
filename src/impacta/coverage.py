"""Run a project's tests while recording per-test coverage."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from impacta.config import Config
from impacta.coverage_plugin import ENV_DATA_FILE, ENV_REPORT, ENV_SOURCES
from impacta.log import event, get_logger

logger = get_logger("coverage")

# pytest exit codes that still produce usable coverage data.
_USABLE_EXIT_CODES = {0, 1, 5}  # all passed, some failed, no tests collected


class CoverageRunError(RuntimeError):
    """Raised when the test run could not produce coverage data."""


@dataclass(frozen=True)
class TestResult:
    """Outcome and total duration (setup, call and teardown) of one test."""

    outcome: str
    duration: float


@dataclass(frozen=True)
class CoverageRun:
    """Where a coverage run wrote its data, how pytest exited and each test's result."""

    data_file: Path
    returncode: int
    output: str
    results: dict[str, TestResult]


def read_results(path: Path) -> dict[str, TestResult]:
    """Read the per-test results written by the pytest plugin."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {
        nodeid: TestResult(outcome=str(item["outcome"]), duration=float(item["duration"]))
        for nodeid, item in raw.items()
    }


def run_with_coverage(
    config: Config,
    tests: Sequence[str] = (),
    *,
    python: str = sys.executable,
    pytest_args: Sequence[str] = (),
) -> CoverageRun:
    """Run pytest on ``tests`` (all tests when empty) and record per-test coverage."""
    work_dir = config.store_path / "coverage"
    work_dir.mkdir(parents=True, exist_ok=True)
    for stale in [*work_dir.glob(".coverage*"), *work_dir.glob("results*.json")]:
        stale.unlink()
    data_file = work_dir / ".coverage"
    report_file = work_dir / "results.json"

    env = os.environ.copy()
    env[ENV_DATA_FILE] = str(data_file)
    env[ENV_SOURCES] = os.pathsep.join(str(config.root / path) for path in config.source_paths)
    env[ENV_REPORT] = str(report_file)
    command = [
        python,
        "-m",
        "pytest",
        "-p",
        "impacta.coverage_plugin",
        "-p",
        "no:cacheprovider",
        *pytest_args,
        *tests,
    ]
    logger.info(event("running tests with coverage", tests=len(tests) or "all"))
    result = subprocess.run(
        command, cwd=config.root, env=env, capture_output=True, text=True, check=False
    )
    output = result.stdout + result.stderr
    if result.returncode not in _USABLE_EXIT_CODES:
        raise CoverageRunError(f"pytest exited with code {result.returncode}:\n{output[-2000:]}")
    return CoverageRun(
        data_file=data_file,
        returncode=result.returncode,
        output=output,
        results=read_results(report_file),
    )
