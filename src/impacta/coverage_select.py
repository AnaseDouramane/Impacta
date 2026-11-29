"""Select tests from the coverage map, at the level of changed lines."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from impacta.git import FileLineChanges
from impacta.store import CoverageMap


@dataclass
class CoverageSelection:
    """Tests chosen because they execute changed lines."""

    tests: dict[str, list[str]] = field(default_factory=dict)  # node id -> reasons

    def add(self, nodeid: str, reason: str) -> None:
        self.tests.setdefault(nodeid, []).append(reason)


def select_by_coverage(store: CoverageMap, changes: Iterable[FileLineChanges]) -> CoverageSelection:
    """Pick the tests that execute at least one changed line."""
    selection = CoverageSelection()
    for change in changes:
        if change.old_path is None:
            continue
        hits = store.tests_covering(change.old_path, change.old_lines)
        for nodeid, lines in sorted(hits.items()):
            selection.add(nodeid, f"runs {change.old_path}:{_format_lines(lines)}")
    return selection


def _format_lines(lines: set[int]) -> str:
    ordered = sorted(lines)
    if len(ordered) <= 3:
        return ",".join(str(line) for line in ordered)
    return f"{ordered[0]}-{ordered[-1]}"
