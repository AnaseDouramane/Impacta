"""A scripted coding-agent session against Impacta's MCP server.

It plays the part an agent would: introduce a change with a bug, ask which
tests matter, run them, read the failure, fix the code and run again. Run it
from the repository root:

    uv run --all-extras python examples/agent_session.py
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import anyio
from mcp.client.client import Client
from mcp.client.stdio import StdioServerParameters

SAMPLE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "sample_project"
# The agent's task: never apply a discount above 100%. Its first attempt slips a zero.
BUGGY = "    percent = min(percent, 100)\n    return cents - round(cents * percent / 1000)\n"
FIXED = "    return cents - round(cents * percent / 100)\n"


def show(title: str, payload: Any) -> None:
    print(f"\n## {title}\n")
    print("```json")
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    print("```")


def git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=demo", "-c", "user.email=demo@example.com", *args],
        cwd=root,
        check=True,
        capture_output=True,
    )


def replace_line(path: Path, old_fragment: str, new_line: str) -> None:
    lines = path.read_text().splitlines(keepends=True)
    path.write_text("".join(new_line if old_fragment in line else line for line in lines))


async def session(root: Path) -> None:
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "impacta", "mcp", "--project", str(root)]
    )
    async with Client(params, read_timeout_seconds=120) as client:
        tools = await client.list_tools()
        show("Tools offered to the agent", [tool.name for tool in tools.tools])
        show("map_status()", (await client.call_tool("map_status", {})).structured_content)

        print(
            "\nTask: cap discounts at 100%. The agent edits `apply_percentage` in"
            " src/shop/discounts.py and slips a zero into the formula."
        )
        replace_line(root / "src/shop/discounts.py", "percent / 100", BUGGY)
        selected = await client.call_tool("select_tests", {})
        show("select_tests()", selected.structured_content)
        ran = await client.call_tool("run_impacted_tests", {})
        show("run_impacted_tests()", ran.structured_content)

        print("\nThe agent reads the failure messages and fixes the slip, keeping the cap.")
        replace_line(root / "src/shop/discounts.py", "percent / 1000", FIXED)
        ran = await client.call_tool("run_impacted_tests", {})
        show("run_impacted_tests() after the fix", ran.structured_content)
        print(
            "\nThe second run selects whole test files: the first run changed the file's"
            " line numbers, so its coverage is marked stale and Impacta stays at file level"
            " for it until the next `impacta map build`. Slower, never unsafe."
        )


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "shop"
        shutil.copytree(SAMPLE, root, ignore=shutil.ignore_patterns("__pycache__", ".impacta"))
        (root / ".gitignore").write_text(".impacta/\n__pycache__/\n")
        git(root, "init", "-q")
        git(root, "add", "-A")
        git(root, "commit", "-qm", "shop")
        subprocess.run(
            [sys.executable, "-m", "impacta", "map", "build", "--project", str(root)],
            check=True,
            capture_output=True,
        )
        print("# Agent session with Impacta's MCP server")
        print("\nA copy of the sample shop project, with a coverage map already built.")
        anyio.run(session, root)


if __name__ == "__main__":
    main()
