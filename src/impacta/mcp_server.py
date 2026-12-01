"""MCP server: lets coding agents ask Impacta which tests to run, and run them.

Install with ``pip install impacta[mcp]`` and start with ``impacta mcp``. The
server speaks MCP over stdio and works on the project it is started in.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from impacta import __version__
from impacta.config import Config, load_config
from impacta.engine import EngineSelection, select

MAX_TESTS = 200

INSTRUCTIONS = """\
Impacta selects the tests affected by the current changes in this repository.
Before pushing or after editing code, call select_tests to see which tests matter,
then run_impacted_tests to run only those. Every selected test comes with the
reason it was selected. If the coverage map is missing or stale, map_status says so.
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

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def select_tests(base: str = "HEAD", budget_seconds: float | None = None) -> dict[str, Any]:
        """List the tests affected by changes since a git ref, and why each was chosen.

        Args:
            base: Git ref to compare the working tree against, e.g. HEAD or main.
            budget_seconds: If set, keep only the riskiest tests that fit in this time.
        """
        return selection_report(_select(config, base, budget_seconds))

    return server


def _select(config: Config, base: str, budget_seconds: float | None) -> EngineSelection:
    from impacta.llm.setup import llm_from_config

    setup = llm_from_config(config)
    return select(
        config, base=base, budget_seconds=budget_seconds, llm=setup.client, llm_prices=setup.prices
    )


def selection_report(selection: EngineSelection, max_tests: int = MAX_TESTS) -> dict[str, Any]:
    """A compact, agent-friendly view of a selection."""
    if selection.needs_full_suite:
        summary = "Run the full suite: " + "; ".join(selection.full_suite_reasons)
    elif not selection.tests:
        summary = f"No tests affected by changes since {selection.base}."
    else:
        summary = (
            f"{len(selection.tests)} test(s) affected by {len(selection.changed_files)} "
            f"changed file(s) since {selection.base}."
        )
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
