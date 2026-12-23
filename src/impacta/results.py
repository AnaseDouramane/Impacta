"""What a test run produces, whatever the language and test runner."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cached_property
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
    # Project files loaded when the test forked a process (multiprocessing with
    # fork): the child can run any of their lines, unmeasured.
    forked: tuple[str, ...] = ()
    # Project files the test read, folders it listed, paths it looked for, by
    # kind (see impacta.touches), while it ran, its fixtures and its file's
    # collection included: what the coverage of code cannot show.
    touched: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class Collection:
    """What the test runner collected, before anything was deselected.

    ``files`` maps each test file it tried to collect to "passed" (all of it),
    "partial" (only the tests asked for by id) or "failed" (it could not be
    imported, so none of its tests are in ``items``). ``args`` are the paths
    and ids the runner was asked for, relative to the project root.
    """

    items: frozenset[str] = frozenset()
    files: dict[str, str] = field(default_factory=dict)
    args: tuple[str, ...] = ()

    @property
    def failed_files(self) -> list[str]:
        return sorted(file for file, outcome in self.files.items() if outcome == "failed")

    @cached_property
    def by_file(self) -> dict[str, list[str]]:
        """The collected items of each test file."""
        grouped: dict[str, list[str]] = {}
        for item in self.items:
            grouped.setdefault(item.split("::", 1)[0], []).append(item)
        return grouped


@dataclass(frozen=True)
class CoverageRun:
    """Where a run left its coverage data, how the test runner exited, and each test's result."""

    data_file: Path
    returncode: int
    output: str
    results: dict[str, TestResult]
    collection: Collection | None = None  # None when the runner does not report it
