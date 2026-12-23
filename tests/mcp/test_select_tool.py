from typing import Any

import pytest
from mcp.client.client import Client

from conftest import call, with_client
from helpers import GitRepo, edit_line


def test_select_tests_reports_affected_tests(repo: GitRepo) -> None:
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return 0")
    report = call(repo, "select_tests")
    assert (
        report["summary"] == "1 test(s) affected by 1 changed file(s) since the last recorded run."
    )
    assert report["tests"] == [
        {
            "nodeid": "tests/test_discounts.py::test_apply_fixed_never_negative",
            "reasons": ["runs src/shop/discounts.py:9"],
        }
    ]
    assert report["full_suite"] is False


def test_select_tests_with_nothing_changed(repo: GitRepo) -> None:
    report = call(repo, "select_tests", {"base": "HEAD"})
    assert report["summary"] == "No tests affected by changes since HEAD."
    assert report["tests"] == []
    report = call(repo, "select_tests")
    assert report["summary"] == "No tests affected by changes since the last recorded run."


def test_select_tests_full_suite_and_untraced(repo: GitRepo) -> None:
    repo.write("requirements.txt", "requests\n")
    repo.write("src/shop/data/currencies.yaml", "EUR: 1\n")
    report = call(repo, "select_tests")
    assert report["full_suite"] is True
    assert report["summary"].startswith("Run the full suite: requirements.txt changed")
    assert "Not traced: src/shop/data/currencies.yaml." in report["summary"]


def test_select_tests_budget(repo: GitRepo) -> None:
    edit_line(repo.root / "src/shop/money.py", 2, "    return int(amount * 100)")
    assert call(repo, "select_tests", {"budget_seconds": 0})["tests"] == []


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("select_tests", {}),
        ("run_impacted_tests", {}),
        ("explain_selection", {"nodeid": "tests/test_discounts.py"}),
    ],
)
def test_base_cannot_be_a_git_option(repo: GitRepo, tool: str, arguments: dict[str, Any]) -> None:
    victim = repo.write("notes.txt", "keep me")
    arguments = {**arguments, "base": f"--output={victim.as_posix()}"}

    async def body(client: Client) -> bool:
        return bool((await client.call_tool(tool, arguments)).is_error)

    assert with_client(repo, body)
    assert victim.read_text(encoding="utf-8") == "keep me"


def _error(repo: GitRepo, tool: str, arguments: dict[str, Any]) -> str:
    async def body(client: Client) -> str:
        result = await client.call_tool(tool, arguments)
        assert result.is_error
        return str(result.content)

    return with_client(repo, body)


def test_an_agent_is_told_what_is_wrong(repo: GitRepo) -> None:
    assert "nope" in _error(repo, "select_tests", {"base": "nope"})
    assert "budget" in _error(repo, "select_tests", {"budget_seconds": -1})


def test_settings_are_read_again_by_a_running_server(repo: GitRepo) -> None:
    pyproject = (repo.root / "pyproject.toml").read_text(encoding="utf-8")

    async def body(client: Client) -> tuple[bool, str]:
        before = await client.call_tool("select_tests", {})
        repo.write("pyproject.toml", pyproject + "\n[tool.impacta]\nfoo = 1\n")
        after = await client.call_tool("select_tests", {})
        assert after.is_error
        return bool(before.is_error), str(after.content)

    failed, message = with_client(repo, body)
    assert not failed
    assert "foo" in message
