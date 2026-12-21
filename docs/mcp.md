# Using Impacta from a coding agent (MCP)

Impacta ships an [MCP](https://modelcontextprotocol.io) server, so a coding agent
can check its own changes before it pushes: ask which tests matter, run only those,
and read failures in a form it can act on.

```bash
pip install "impacta[mcp] @ git+https://github.com/AnaseDouramane/Impacta.git"
impacta map build      # once, in the project, for line-level selection
impacta mcp            # what the client starts; it speaks MCP over stdio
```

## Client configuration

Most clients take the same shape: a server name, a command and its arguments.
Point the command at the project with `--project` if the client does not start
it in the project directory.

```json
{
  "mcpServers": {
    "impacta": {
      "command": "impacta",
      "args": ["mcp", "--project", "/path/to/your/project"]
    }
  }
}
```

Without installing anything globally, through uv:

```json
{
  "mcpServers": {
    "impacta": {
      "command": "uvx",
      "args": ["--from", "impacta[mcp] @ git+https://github.com/AnaseDouramane/Impacta.git", "impacta", "mcp"]
    }
  }
}
```

- **Cursor**: put the first snippet in `.cursor/mcp.json` in the project.
- **VS Code**: put it in `.vscode/mcp.json`, with `"servers"` instead of
  `"mcpServers"` and `"type": "stdio"` in the server entry.
- **Any other client**: register a stdio server with the command `impacta mcp`.

## Tools

| Tool | Changes anything | What it does |
| --- | --- | --- |
| `select_tests(base, budget_seconds)` | no | The tests affected by changes since `base`, each with its reasons. |
| `run_impacted_tests(base, budget_seconds, timeout_seconds)` | the coverage map | Runs those tests and returns counts and, for each failure, the failing line, the error and its location. |
| `explain_selection(nodeid, base)` | no | Why one test is or is not selected. |
| `map_status()` | no | Whether the coverage map is usable, with advice. |

The resource `impacta://last-run` holds the results of the latest run.

Every answer starts with a one-line `summary`, so an agent can decide what to do
next without parsing the rest.

## A good loop for agents

1. After editing, call `select_tests`. If it says the full suite is needed, the change
   touched dependencies or pytest configuration.
2. Call `run_impacted_tests`. On failure, read `failures[].message`: it is the
   assertion and the values, not the whole traceback.
3. Fix, then call `run_impacted_tests` again. The map updates as tests run.
4. Before opening a pull request, let CI run the full suite. Impacta shortens the
   inner loop; it does not replace the final check.

`run_impacted_tests` stops after `timeout_seconds` (600 by default), and stops pytest
when the client cancels the call.

[`agent-session.md`](agent-session.md) shows a full session, produced by
[`examples/agent_session.py`](https://github.com/AnaseDouramane/Impacta/blob/main/examples/agent_session.py): a scripted agent
introduces a bug, runs the selected tests, reads the failures and fixes it.
