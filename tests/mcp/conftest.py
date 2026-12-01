from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

import anyio
import pytest
from mcp.client.client import Client

from helpers import GitRepo, sample_repo_with_map
from impacta.mcp_server import create_server

T = TypeVar("T")


@pytest.fixture
def repo(git_repo: GitRepo) -> GitRepo:
    return sample_repo_with_map(git_repo)


def call(repo: GitRepo, tool: str, arguments: dict[str, Any] | None = None) -> Any:
    """Call a tool on a fresh in-process server and return its structured result."""

    async def go() -> Any:
        async with Client(create_server(repo.root)) as client:
            result = await client.call_tool(tool, arguments or {})
            assert not result.is_error, result.content
            return result.structured_content

    return anyio.run(go)


def with_client(repo: GitRepo, body: Callable[[Client], Awaitable[T]]) -> T:
    async def go() -> T:
        async with Client(create_server(repo.root)) as client:
            return await body(client)

    return anyio.run(go)
