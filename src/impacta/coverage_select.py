"""Select tests from the coverage map, at the level of changed lines."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from impacta.git import FileLineChanges
from impacta.store import CoverageMap


@dataclass
class CoverageSelection:
    """Tests chosen because they execute changed lines.

    ``fallback`` lists files the coverage map cannot answer for, with the
    reason. Their impact has to be worked out at file level instead, from the
    import graph.
    """

    tests: dict[str, list[str]] = field(default_factory=dict)  # node id -> reasons
    fallback: dict[str, str] = field(default_factory=dict)  # path -> reason

    def add(self, nodeid: str, reason: str) -> None:
        self.tests.setdefault(nodeid, []).append(reason)


def select_by_coverage(store: CoverageMap, changes: Iterable[FileLineChanges]) -> CoverageSelection:
    """Pick the tests that execute at least one changed line."""
    selection = CoverageSelection()
    stale = store.stale_files()
    for change in changes:
        if change.old_path is None:
            selection.fallback[change.new_path or ""] = "new file"
            continue
        if change.new_path is None:
            selection.fallback[change.old_path] = "file deleted"
            continue
        if not store.has_file(change.old_path):
            selection.fallback[change.old_path] = "not in the coverage map"
            continue
        if change.old_path in stale:
            selection.fallback[change.old_path] = "coverage of this file is out of date"
        at_import = change.old_lines & store.import_time_lines(change.old_path)
        if at_import:
            selection.fallback[change.old_path] = (
                f"changes code that runs at import time (line {_format_lines(at_import)})"
            )
        hits = store.tests_covering(change.old_path, change.old_lines)
        for nodeid, lines in sorted(hits.items()):
            selection.add(nodeid, f"runs {change.old_path}:{_format_lines(lines)}")
    return selection


def _format_lines(lines: set[int]) -> str:
    ordered = sorted(lines)
    if len(ordered) <= 3:
        return ",".join(str(line) for line in ordered)
    return f"{ordered[0]}-{ordered[-1]}"
