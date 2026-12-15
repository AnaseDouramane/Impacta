"""What a test run produces, whatever the language and test runner."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


class CoverageRunError(RuntimeError):
    """Raised when the test run could not produce coverage data."""


@dataclass(frozen=True)
class TestResult:
    """Outcome and total duration (setup, call and teardown) of one test."""

    __test__ = False  # not a pytest test class, despite the name

    outcome: str
    duration: float
    message: str = ""  # a compact failure report, for failed tests
    fixtures: tuple[str, ...] = ()  # wider-scoped fixtures the test uses, set up maybe once


@dataclass(frozen=True)
class CoverageRun:
    """Where a run left its coverage data, how the test runner exited, and each test's result."""

    data_file: Path
    returncode: int
    output: str
    results: dict[str, TestResult]
