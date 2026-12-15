"""End to end over stdio, the way an agent's MCP client talks to the server."""

import sys

import anyio
from mcp.client.client import Client
from mcp.client.stdio import StdioServerParameters

from helpers import GitRepo, edit_line


def test_agent_session_over_stdio(repo: GitRepo) -> None:
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return 1")
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "impacta", "mcp", "--project", str(repo.root)],
        cwd=str(repo.root),
    )

    async def session() -> tuple[list[str], dict[str, object], dict[str, object]]:
        async with Client(params, read_timeout_seconds=120) as client:
            tools = sorted(tool.name for tool in (await client.list_tools()).tools)
            selected = await client.call_tool("select_tests", {})
            ran = await client.call_tool("run_impacted_tests", {})
            return tools, selected.structured_content or {}, ran.structured_content or {}

    tools, selected, ran = anyio.run(session)
    assert tools == ["explain_selection", "map_status", "run_impacted_tests", "select_tests"]
    assert (
        selected["summary"]
        == "1 test(s) affected by 1 changed file(s) since the last recorded run."
    )
    assert ran["summary"] == "Ran 1 test(s) (1 selected): 1 failed."
    (failure,) = ran["failures"]  # type: ignore[misc]
    assert "apply_fixed" in failure["message"]  # type: ignore[index]
