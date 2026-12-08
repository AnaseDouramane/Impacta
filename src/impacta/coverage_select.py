"""Select tests from the coverage map, at the level of changed lines."""

from __future__ import annotations

import ast
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from impacta.git import FileLineChanges
from impacta.store import CoverageMap

SourceReader = Callable[[str], str | None]


@dataclass(frozen=True)
class FunctionSpan:
    """Where a function's signature and body sit in its file."""

    name: str
    signature: frozenset[int]  # the def line and any continuation lines, not decorators
    body: frozenset[int]


def function_spans(source: str) -> list[FunctionSpan]:
    """Signature and body lines of every function in ``source``."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    spans = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) or not node.body:
            continue
        first_body_line = node.body[0].lineno
        end = node.end_lineno or first_body_line
        if first_body_line == node.lineno:  # one-liner: def f(): return 1
            continue
        spans.append(
            FunctionSpan(
                name=node.name,
                signature=frozenset(range(node.lineno, first_body_line)),
                body=frozenset(range(first_body_line, end + 1)),
            )
        )
    return spans


@dataclass
class CoverageSelection:
    """Tests chosen because they execute changed lines.

    ``fallback`` lists files the coverage map cannot answer for, with the
    reason. Their impact has to be worked out at file level instead, from the
    import graph.
    """

    tests: dict[str, list[str]] = field(default_factory=dict)  # node id -> reasons
    fallback: dict[str, str] = field(default_factory=dict)  # path -> reason
    never_imported: list[str] = field(default_factory=list)  # no test imported these

    def add(self, nodeid: str, reason: str) -> None:
        self.tests.setdefault(nodeid, []).append(reason)


def select_by_coverage(
    store: CoverageMap,
    changes: Iterable[FileLineChanges],
    read_source: SourceReader | None = None,
    is_source: Callable[[str], bool] | None = None,
) -> CoverageSelection:
    """Pick the tests that execute at least one changed line.

    A changed line that runs at import time usually means the file has to be
    handled at file level. The exception is a function signature (its
    ``def`` line): what a signature change affects is every call, and every
    call runs the function's body, so the tests that run the body are the
    ones to pick. ``read_source`` returns a file's content at the map's
    commit, which is needed to find function signatures.

    A project source file (``is_source``) that a map of the whole suite never
    saw was never imported by any test: a change to it selects nothing by
    itself. Whatever would now import it is changed too, and selected for.
    """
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
            if store.complete and is_source is not None and is_source(change.old_path):
                selection.never_imported.append(change.old_path)
            else:
                selection.fallback[change.old_path] = "not in the coverage map"
            continue
        if change.old_path in stale:
            selection.fallback[change.old_path] = "coverage of this file is out of date"
        at_import = change.old_lines & store.import_time_lines(change.old_path)
        source = read_source(change.old_path) if at_import and read_source else None
        for span in function_spans(source) if source else []:
            touched = at_import & span.signature
            if not touched:
                continue
            at_import -= touched
            reason = f"calls {span.name}(), whose signature changed (line {_format_lines(touched)})"
            for nodeid in sorted(store.tests_covering(change.old_path, set(span.body))):
                selection.add(nodeid, reason)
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
