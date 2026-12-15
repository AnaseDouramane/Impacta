import json

from mcp.client.client import Client

from conftest import call, with_client
from helpers import GitRepo, edit_line


def _read_last_run(repo: GitRepo) -> dict[str, object]:
    async def read(client: Client) -> dict[str, object]:
        resources = await client.list_resources()
        assert [str(r.uri) for r in resources.resources] == ["impacta://last-run"]
        result = await client.read_resource("impacta://last-run")
        data: dict[str, object] = json.loads(result.contents[0].text)  # type: ignore[union-attr]
        return data

    return with_client(repo, read)


def test_last_run_before_any_run(repo: GitRepo) -> None:
    assert _read_last_run(repo) == {"available": False}


def test_last_run_after_a_run(repo: GitRepo) -> None:
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return 1")
    call(repo, "run_impacted_tests")
    last = _read_last_run(repo)
    assert last["selected"] == ["tests/test_discounts.py::test_apply_fixed_never_negative"]
    assert last["failed"] == 1
    assert last["base"] is None  # every change since the last recorded run
