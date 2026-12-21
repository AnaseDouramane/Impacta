# Impacta

**Run only the tests your change affects.**

Coding agents write code in seconds, then wait for a CI run that executes every
test, most of which have nothing to do with the change. Impacta works out which
tests a change can affect and runs only those, locally or in CI, with the full
suite kept as the safety net.

```bash
pip install "git+https://github.com/AnaseDouramane/Impacta.git"
impacta map build     # once: record which lines each test runs
impacta run           # then: run the tests your changes affect
```

On seven projects it was never tuned on, Impacta caught 152 of 152 bugs in the
source (42 of them real bug fixes undone), 153 of 154 in test code and 107 of 107
with a map ten commits old, while running about a quarter of the tests on average
and an eighth on a typical change.
[How that was measured](validation.md).

## Where to go next

- [Quickstart](quickstart.md): from install to a selected test run in five minutes.
- [CI](ci.md): the GitHub Action, the cached coverage map and the selection check.
- [Coding agents](mcp.md): the MCP server and a recommended loop.
- [Data files and the model layer](llm.md): changes that are not Python.
- [How it works](architecture.md): coverage contexts, the import graph and the rules.
- [Compared with other tools](comparison.md): testmon, hosted services, build systems.
- [Limits and known false negatives](limitations.md): what can be missed, and what to do.
- [Write-up](writeup.md): how the benchmark was built and what it changed.
