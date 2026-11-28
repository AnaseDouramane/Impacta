# Impacta

**Run only the tests your change affects.**

[![CI](https://github.com/AnaseDouramane/Impacta/actions/workflows/ci.yml/badge.svg)](https://github.com/AnaseDouramane/Impacta/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue)
![Status](https://img.shields.io/badge/status-early%20development-orange)

> Impacta is in early development. `impacta graph` works today; the other
> commands below describe where the project is going.

## The problem

Coding agents write code in seconds, then wait 30 to 60 minutes for CI to tell
them whether it works. Most teams still run every test on every change, so the
feedback loop gets slower as the test suite grows, and agents grow it fast.

Most of those tests have nothing to do with the change. A fix in a date helper
does not need the payment integration tests, but CI runs them anyway.

## What Impacta does

Impacta works out which tests can be affected by a change and runs only those,
locally, before the code is pushed.

- **Static analysis.** It builds the import graph of your project and finds the
  tests that depend, directly or transitively, on the modules you changed.
- **Per-test coverage.** It records which lines each test executes, so a change
  to one function selects the tests that actually run it.
- **Safety first.** Changes that can affect everything (`conftest.py`,
  dependencies, configuration) trigger the full suite. An optional language
  model pass can only *add* tests, for files that imports cannot see, such as
  YAML, SQL or fixtures. It never removes any.
- **Built for agents.** An MCP server lets coding agents ask which tests to run,
  run them, and read failures in a compact form.
- **Measured, not promised.** A benchmark replays real commits from open-source
  projects, injects bugs into the changed lines, and reports how many tests
  Impacta skips and how many bugs it would have missed.

## Goals

1. Cut the tests run per change by an order of magnitude on typical projects.
2. Keep missed failures close to zero, and publish the number honestly.
3. Fit inside an agent's inner loop: answers in seconds, not minutes.
4. Stay a safety layer, not a replacement: the full suite still runs before merge.

## Scope

Python projects tested with pytest. Other languages are out of scope until the
Python version is solid.

## Planned usage

```bash
pip install impacta

impacta graph shop.money   # what a module imports, what depends on it, which tests reach it
impacta map build          # record which code each test exercises
impacta select             # list the tests affected by your current changes
impacta run                # run them and keep the map up to date
impacta mcp                # start the MCP server for coding agents
```

Settings live in `pyproject.toml`:

```toml
[tool.impacta]
source-paths = ["src"]
test-paths = ["tests"]
ignore = ["docs/**"]
always-run = ["tests/test_smoke.py"]
```

## Development

```bash
git clone https://github.com/AnaseDouramane/Impacta.git
cd Impacta
uv sync
uv run pre-commit install
uv run pytest
```

## License

MIT
