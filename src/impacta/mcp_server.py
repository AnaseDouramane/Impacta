"""MCP server: lets coding agents ask Impacta which tests to run, and run them.

Install with
``pip install "impacta[mcp] @ git+https://github.com/AnaseDouramane/Impacta.git"``
and start with ``impacta mcp``. The server speaks MCP over stdio and works on the
project it is started in.
"""

from __future__ import annotations

import json
import threading
from dataclasses import asdict
from functools import partial
from pathlib import Path
from typing import Any

import anyio
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from impacta import __version__
from impacta.config import Config, load_config
from impacta.engine import EngineSelection, select
from impacta.errors import UserError
from impacta.results import CoverageRunError
from impacta.runs import load_last_run, run_selection, settle
from impacta.status import map_status
from impacta.store import CoverageMap

MAX_TESTS = 200
DEFAULT_TIMEOUT = 600.0

INSTRUCTIONS = """\
Impacta selects the tests affected by the current changes in this repository.
Before pushing or after editing code, call select_tests to see which tests matter,
then run_impacted_tests to run only those. Every selected test comes with the
reason it was selected. If the coverage map is missing or behind, map_status says so.
"""


def create_server(project: Path | None = None) -> MCPServer:
    """Build the server for the project containing ``project`` (default: cwd)."""
    config = load_config(project)
    server = MCPServer(
        "impacta",
        instructions=INSTRUCTIONS,
        version=__version__,
        description=f"Test selection for {config.root.name}",
    )
    root = config.root

    def settings() -> Config:
        """The settings as they are now: the server outlives edits to them."""
        try:
            return load_config(root)
        except UserError as exc:
            raise ToolError(str(exc)) from exc

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def select_tests(
        base: str | None = None, budget_seconds: float | None = None
    ) -> dict[str, Any]:
        """List the tests affected by your changes, and why each was chosen.

        Args:
            base: Git ref to count changes from, e.g. main. Leave it out to count
                every change since the last recorded run, committed or not.
            budget_seconds: If set, keep only the riskiest tests that fit in this time.
        """
        return selection_report(_select(settings(), base, budget_seconds))

    @server.tool()
    async def run_impacted_tests(
        base: str | None = None,
        budget_seconds: float | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT,
    ) -> dict[str, Any]:
        """Run only the tests affected by your changes, and report the results.

        Also keeps Impacta's coverage map up to date. Runs the full suite when a
        change can affect every test (dependencies, pytest configuration).
        Failures come back with a short report: the failing line, the error
        and where it happened.

        Args:
            base: Git ref to count changes from, e.g. main. Leave it out to count
                every change since the last recorded run, committed or not.
            budget_seconds: If set, run only the riskiest tests that fit in this time.
            timeout_seconds: Stop the run after this many seconds.
        """
        config = settings()
        selection = await anyio.to_thread.run_sync(_select, config, base, budget_seconds)
        if not settle(selection):
            return {"summary": f"No tests affected by changes since {selection.since}.", "ran": 0}
        cancel = threading.Event()
        try:
            report = await anyio.to_thread.run_sync(
                partial(run_selection, config, selection, timeout=timeout_seconds, cancel=cancel),
                abandon_on_cancel=True,
            )
        except CoverageRunError as exc:
            return {"summary": "Could not run the tests.", "error": str(exc)[-2000:], "ran": 0}
        except anyio.get_cancelled_exc_class():
            cancel.set()  # the worker thread kills pytest
            raise
        scope = "full suite" if report.full_suite else f"{len(selection.tests)} selected"
        return {
            "summary": f"Ran {report.ran} test(s) ({scope}): {report.verdict}.",
            **report.to_dict(),
        }

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def explain_selection(nodeid: str, base: str | None = None) -> dict[str, Any]:
        """Explain why a test is, or is not, selected for your changes.

        Args:
            nodeid: A pytest node id (tests/test_x.py::test_y) or a test file path.
            base: Git ref to count changes from; leave it out for every change
                since the last recorded run.
        """
        return explain(_select(settings(), base, None), nodeid)

    @server.resource(
        "impacta://last-run",
        name="last-run",
        description="Results of the most recent run_impacted_tests or `impacta run`.",
        mime_type="application/json",
    )
    def last_run() -> str:
        return json.dumps(load_last_run(settings()) or {"available": False}, indent=2)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def map_status() -> dict[str, Any]:
        """Say whether the coverage map exists, how old it is and whether to rebuild it.

        Without a usable map, selection still works from the import graph, at
        file level instead of line level.
        """
        return status_report(settings())

    return server


def status_report(config: Config) -> dict[str, Any]:
    """The map's freshness, with plain advice for an agent."""
    if not config.map_path.is_file():
        return {
            "exists": False,
            "usable": False,
            "advice": "No coverage map. Run `impacta map build` once for line-level selection.",
        }
    with CoverageMap.open(config) as store:
        status = map_status(store, config.root)
    if status.usable:
        behind = status.commits_behind or 0
        advice = "The map is usable."
        if behind > 20 or len(status.modified_files) > 50:
            advice += (
                " Many changes since it was last updated; running the selected tests updates it."
            )
    else:
        advice = "The map cannot be used. Run `impacta map build`."
    return {**asdict(status), "usable": status.usable, "advice": advice}


def explain(selection: EngineSelection, nodeid: str) -> dict[str, Any]:
    """Why ``nodeid`` is in the selection, or why it is not."""
    file = nodeid.split("::", 1)[0]
    function = nodeid.split("[", 1)[0]
    if selection.needs_full_suite:
        return {
            "nodeid": nodeid,
            "selected": True,
            "reasons": [f"full suite: {r}" for r in selection.full_suite_reasons],
        }
    reasons: list[str] = []
    for test in selection.tests:
        if test.path in {nodeid, file, function} or test.path.startswith(f"{nodeid}::"):
            reasons += [f"{test.path}: {r}" if test.path != nodeid else r for r in test.reasons]
    if reasons:
        return {"nodeid": nodeid, "selected": True, "reasons": reasons}
    changed = len(selection.changed_files)
    why = (
        f"none of the {changed} changed file(s) since {selection.since} reaches it: "
        "it runs no changed line and imports no changed module"
        if changed
        else f"nothing changed since {selection.since}"
    )
    return {"nodeid": nodeid, "selected": False, "reasons": [], "why_not": why}


def _select(config: Config, base: str | None, budget_seconds: float | None) -> EngineSelection:
    from impacta.llm.setup import llm_from_config

    setup = llm_from_config(config)
    try:
        return select(
            config,
            base=base,
            budget_seconds=budget_seconds,
            llm=setup.client,
            llm_prices=setup.prices,
        )
    except UserError as exc:  # the agent is told what to put right
        raise ToolError(str(exc)) from exc


def selection_report(selection: EngineSelection, max_tests: int = MAX_TESTS) -> dict[str, Any]:
    """A compact, agent-friendly view of a selection."""
    if selection.needs_full_suite:
        summary = "Run the full suite: " + "; ".join(selection.full_suite_reasons)
    elif not selection.tests:
        summary = f"No tests affected by changes since {selection.since}."
    else:
        summary = (
            f"{len(selection.tests)} test(s) affected by {len(selection.changed_files)} "
            f"changed file(s) since {selection.since}."
        )
    if selection.warning:
        summary += f" Warning: {selection.warning}"
    if selection.untraced_changes:
        summary += " Not traced: " + ", ".join(selection.untraced_changes) + "."
    tests = [{"nodeid": t.path, "reasons": list(t.reasons)} for t in selection.tests]
    return {
        "summary": summary,
        "full_suite": selection.needs_full_suite,
        "full_suite_reasons": selection.full_suite_reasons,
        "tests": tests[:max_tests],
        "truncated": len(tests) > max_tests,
        "changed_files": selection.changed_files,
        "untraced_changes": selection.untraced_changes,
        "strategy": selection.strategy,
        "base": selection.base,
    }
