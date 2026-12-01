from pathlib import Path

import anyio
from mcp.client.client import Client

from impacta import __version__
from impacta.mcp_server import create_server


def test_server_identifies_itself(sample_project: Path) -> None:
    server = create_server(sample_project)

    async def handshake() -> tuple[str, str, str | None]:
        async with Client(server) as client:
            info = client.server_info
            return info.name, info.version, client.instructions

    name, version, instructions = anyio.run(handshake)
    assert (name, version) == ("impacta", __version__)
    assert instructions and "select_tests" in instructions


def test_tools_are_described_for_agents(sample_project: Path) -> None:
    async def tools() -> list[tuple[str, str, dict[str, object], bool]]:
        async with Client(create_server(sample_project)) as client:
            listed = await client.list_tools()
            return [
                (
                    tool.name,
                    tool.description or "",
                    tool.input_schema.get("properties", {}),
                    bool(tool.annotations and tool.annotations.read_only_hint),
                )
                for tool in listed.tools
            ]

    by_name = {
        name: (description, props, read_only)
        for name, description, props, read_only in anyio.run(tools)
    }
    assert set(by_name) == {"select_tests", "run_impacted_tests", "explain_selection", "map_status"}
    for description, _, _ in by_name.values():
        assert len(description) > 40
    assert by_name["select_tests"][2] is True
    assert by_name["run_impacted_tests"][2] is False  # it updates the coverage map
    assert set(by_name["run_impacted_tests"][1]) == {"base", "budget_seconds", "timeout_seconds"}
