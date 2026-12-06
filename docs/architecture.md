# How it works

Impacta answers one question: given the changes since a git ref, which tests can
notice them? It combines two sources of evidence and a set of rules, and it always
errs towards running more.

```mermaid
flowchart LR
    diff["git diff<br/>since the map's commit"] --> lines["changed lines"]
    diff --> files["changed files"]
    lines --> cov["coverage map<br/>(which test ran which line)"]
    cov -->|"body lines"| tests["selected tests"]
    cov -->|"import-time code,<br/>new or unknown files"| graph["import graph<br/>(who imports whom)"]
    files --> graph
    graph --> tests
    files --> refs["name tracing<br/>(data, templates, fixtures)"]
    refs --> tests
    refs -->|"nothing names it"| llm["optional model<br/>(can only add)"]
    llm --> tests
    files --> rules["rules<br/>(dependencies, conftest)"]
    rules --> tests
    tests --> order["order: failures, new, fastest"]
```

## The coverage map

`impacta map build` runs the suite with a small pytest plugin. Before each test it
switches coverage.py's *dynamic context* to the test's node id, so every executed line
is recorded against the test that ran it. Lines that run outside any test, which is
mostly module-level code executed at import, are kept apart.

The map lives in `.impacta/map.sqlite`. Lines are stored per test and per file as
coverage.py *numbits*, a compact bit set, so finding the tests that run any of a set
of lines is one indexed query. The map is stamped with the commit it was built on and
the hash of every file it measured.

## From a diff to tests

1. **Line numbers.** The diff is taken from the map's commit, not from `--base`, so
   changed line numbers match what the map recorded. Only files that changed since
   `--base` are kept. A pure insertion has no old line, so the lines around it count:
   code inserted into a function body runs whenever its neighbours run.
2. **Lines inside function bodies** select exactly the tests that ran them.
3. **A changed function signature** selects the tests that run the function's body:
   every call runs the body, and calls are what a signature change affects.
4. **Everything else that runs at import time** (imports, constants, class
   definitions), new files and files the map has not seen go to the import graph.
5. **The import graph** is built from the source with `ast`, never by importing it.
   Relative imports are resolved, re-exports followed, imports under
   `if TYPE_CHECKING:` ignored, and a package's `__init__` counts as imported by
   everything inside it. A test is selected when it imports, directly or not, a
   changed module. Parsed imports are cached by file content hash.
6. **Non-Python files** are traced to the code that names them; for the rest an
   optional model can add tests, never remove them.
7. **Rules** widen the selection for what nothing can trace: dependency and packaging
   files run the full suite, a `conftest.py` selects its directory, a deleted module
   runs the full suite.

## Staying correct over time

- After a partial run, files whose content changed are marked **stale**: their line
  numbers no longer match the map's commit, so they are handled at file level until
  the next full build.
- A map whose commit is not an ancestor of `HEAD` (after a rebase onto other history)
  is not used at all.
- In CI, every full run first asks what a selected run would have picked, then reports
  any failing test it would have skipped.

## Ordering and budgets

Tests that failed last time run first, then tests never run before, then the rest from
fastest to slowest, so a failure shows up as early as possible. With a time budget,
tests are ranked by risk: a recent failure, a new test, a changed line it runs (line
evidence counts more than import evidence), with flaky tests counted less.

## Code map

| Module | Role |
| --- | --- |
| `coverage_plugin.py`, `coverage.py` | Run pytest with per-test contexts |
| `store.py`, `status.py` | The SQLite map, its freshness |
| `git.py` | Changed files and line ranges |
| `imports.py`, `graph.py`, `discovery.py`, `cache.py` | The import graph |
| `coverage_select.py`, `selectors.py`, `engine.py` | Selection |
| `rules.py`, `noncode.py`, `references.py`, `llm/` | What the graph cannot see |
| `ordering.py`, `budget.py`, `sharding.py` | Order, budgets, shards |
| `cli.py`, `pytest_plugin.py`, `mcp_server.py`, `ci.py` | The ways in |
