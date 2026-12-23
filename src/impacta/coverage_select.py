"""Select tests from the coverage map, at the level of changed lines."""

from __future__ import annotations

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


SpanFinder = Callable[[str], list[FunctionSpan]]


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
    # Files with a changed signature: known here by its callers, but code can
    # also look at it by name, without a call.
    signatures: set[str] = field(default_factory=set)

    def add(self, nodeid: str, reason: str) -> None:
        self.tests.setdefault(nodeid, []).append(reason)


def select_by_coverage(
    store: CoverageMap,
    changes: Iterable[FileLineChanges],
    read_source: SourceReader | None = None,
    is_source: Callable[[str], bool] | None = None,
    spans: SpanFinder | None = None,
    read_current: SourceReader | None = None,
    inert: Callable[[str, str, set[int]], set[int]] | None = None,
    docstrings: Callable[[str], set[int]] | None = None,
    read_docstrings: Callable[[str], set[int]] | None = None,
) -> CoverageSelection:
    """Pick the tests that execute at least one changed line.

    A changed line that runs at import time usually means the file has to be
    handled at file level. The exception is a function signature (its
    ``def`` line): what a signature change affects is every call, and every
    call runs the function's body, so the tests that run the body are the
    ones to pick. ``read_source`` returns a file's content at the map's
    commit, and ``spans`` finds the functions in it (the language decides).

    A project source file (``is_source``) that a map of the whole suite never
    saw was never imported by any test: a change to it selects nothing by
    itself. Whatever would now import it is changed too, and selected for.
    """
    selection = CoverageSelection()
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
        recorded = store.import_time_lines(change.old_path)
        at_import = change.old_lines & recorded
        source = read_source(change.old_path) if read_source and spans else None
        found = spans(source) if spans and source else []
        if not recorded and source is not None and spans:
            # No import of the file was measured: it was loaded before measuring
            # began (by the test runner or a plugin), in a thread, or first
            # inside a test. Or it had nothing to run (an empty __init__.py).
            # Either way every changed line outside the functions runs at import.
            inside = {line for span in found for line in span.body | span.signature}
            at_import |= change.old_lines - inside
            if not source.strip() and change.new_lines:
                at_import.add(1)
        current = read_current(change.new_path) if read_current is not None else None
        if spans and current is not None and (is_source is None or is_source(change.old_path)):
            # A definition added after a function: the old lines around it are
            # in that function's body, and only the new ones say it runs at import.
            bodies = {line for span in spans(current) for line in span.body}
            if not at_import and bodies and change.new_lines - bodies:
                at_import = set(change.old_lines) or {1}
        for span in found:
            # A signature runs at import, recorded or not: every call sees the change.
            touched = change.old_lines & span.signature
            if not touched:
                continue
            at_import -= touched
            selection.signatures.add(change.old_path)
            reason = f"calls {span.name}(), whose signature changed (line {_format_lines(touched)})"
            for nodeid in sorted(store.tests_covering(change.old_path, set(span.body))):
                selection.add(nodeid, reason)
        lines = change.old_lines
        documented = docstrings(source) & lines if docstrings is not None and source else set()
        if documented and read_docstrings is not None and source:
            # A docstring something reads (a decorator building a command's
            # help, a test comparing __doc__) is a value, bound with its
            # definition: follow it as the definition's import-time change.
            at_import |= read_docstrings(source) & documented
        if at_import:
            selection.fallback[change.old_path] = (
                f"changes code that runs at import time (line {_format_lines(at_import)})"
            )
        if documented:
            # A docstring is run by no test, except the doctests collected from
            # it: the items the file itself holds. Code that imports the file
            # in a child process records its docstring lines; they are not code.
            lines = lines - documented
            if is_source is None or is_source(change.old_path):
                for nodeid in store.tests_in_file(change.old_path):
                    selection.add(nodeid, f"a docstring of {change.old_path} changed")
        if inert is not None and source is not None and current is not None:
            # Tests that only defined the function (imported its module) cannot
            # see a signature change that runs nothing new when defining it.
            lines = lines - inert(source, current, set(lines))
        hits = store.tests_covering(change.old_path, lines)
        for nodeid, lines in sorted(hits.items()):
            selection.add(nodeid, f"runs {change.old_path}:{_format_lines(lines)}")
    return selection


def _format_lines(lines: set[int]) -> str:
    ordered = sorted(lines)
    if len(ordered) <= 3:
        return ",".join(str(line) for line in ordered)
    return f"{ordered[0]}-{ordered[-1]}"
