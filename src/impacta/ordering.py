"""Run the tests most likely to fail first, so feedback comes as early as possible."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from impacta.coverage import TestResult
from impacta.select import SelectedTest

FAILED, UNKNOWN, PASSED = 0, 1, 2


def summarize(nodeid: str, results: Mapping[str, TestResult]) -> tuple[int, float]:
    """Return ``(group, duration)`` for a test or a whole test file.

    The group is ``FAILED`` if the test (or any test in the file) failed last
    time, ``UNKNOWN`` if it never ran, ``PASSED`` otherwise.
    """
    if "::" in nodeid:
        matching = [results[nodeid]] if nodeid in results else []
    else:
        prefix = f"{nodeid}::"
        matching = [result for key, result in results.items() if key.startswith(prefix)]
    if not matching:
        return UNKNOWN, 0.0
    duration = sum(result.duration for result in matching)
    if any(result.outcome == "failed" for result in matching):
        return FAILED, duration
    return PASSED, duration


def order_tests(
    tests: Sequence[SelectedTest], results: Mapping[str, TestResult]
) -> list[SelectedTest]:
    """Recent failures first, then tests never run, then the rest from fastest to slowest."""

    def key(test: SelectedTest) -> tuple[int, float, str]:
        group, duration = summarize(test.path, results)
        return group, duration, test.path

    return sorted(tests, key=key)
