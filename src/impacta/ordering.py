"""Run the tests most likely to fail first, so feedback comes as early as possible."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from impacta.results import TestResult
from impacta.select import SelectedTest

FAILED, UNKNOWN, PASSED = 0, 1, 2


class LastRun:
    """The last known results, asked about by any id: a test, all its cases, a class, a file."""

    def __init__(self, results: Mapping[str, TestResult]) -> None:
        self.results = results
        self._by_prefix: dict[str, list[TestResult]] | None = None

    def summarize(self, nodeid: str) -> tuple[int, float]:
        """Return ``(group, duration)`` for the tests ``nodeid`` names.

        The group is ``FAILED`` if any of them failed last time, ``UNKNOWN`` if
        none ever ran, ``PASSED`` otherwise.
        """
        known = self.results.get(nodeid)
        matching = [known] if known is not None else self._prefixes().get(nodeid, [])
        if not matching:
            return UNKNOWN, 0.0
        duration = sum(result.duration for result in matching)
        if any(result.outcome == "failed" for result in matching):
            return FAILED, duration
        return PASSED, duration

    def _prefixes(self) -> dict[str, list[TestResult]]:
        """The results under every id wider than a test, listed once."""
        if self._by_prefix is None:
            self._by_prefix = {}
            for nodeid, result in self.results.items():
                function, case, _ = nodeid.partition("[")
                wider = [function] if case else []
                parts = function.split("::")
                wider += ["::".join(parts[:end]) for end in range(1, len(parts))]
                for name in wider:
                    self._by_prefix.setdefault(name, []).append(result)
        return self._by_prefix


def order_tests(
    tests: Sequence[SelectedTest], results: Mapping[str, TestResult]
) -> list[SelectedTest]:
    """Recent failures first, then tests never run, then the rest from fastest to slowest."""

    last = LastRun(results)

    def key(test: SelectedTest) -> tuple[int, float, str]:
        group, duration = last.summarize(test.path)
        return group, duration, test.path

    return sorted(tests, key=key)
