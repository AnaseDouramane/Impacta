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
