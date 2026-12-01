"""MCP server: lets coding agents ask Impacta which tests to run, and run them.

Install with ``pip install impacta[mcp]`` and start with ``impacta mcp``. The
server speaks MCP over stdio and works on the project it is started in.
"""

from __future__ import annotations

from pathlib import Path

from mcp.server.mcpserver import MCPServer

from impacta import __version__
from impacta.config import load_config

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
    return server
