# Limits and known false negatives

A test selection tool is only as useful as it is honest about what it misses. A
*false negative* is a test that would fail but is not selected. These are the cases
known to cause one, what Impacta does about each, and what you can do.

## Known false negatives

| Case | Example | What Impacta does | What you can do |
| --- | --- | --- | --- |
| Dynamic imports | `importlib.import_module(f"plugins.{name}")` | Not in the import graph; caught by coverage only if a test ran that path when the map was built | Rebuild the map; add the test to `always-run` |
| Data read through computed paths | `open(f"{kind}.json")` | No file names it, so it is reported as untraced | Enable the [model layer](llm.md); `always-run` |
| Code no test ran when it was recorded | A new branch inside an existing function, reached only by a new test | The new test file is selected because it changed; an old test reaching the branch only through new code is not until it runs again | `pytest --impacta-all` now and then; full runs in CI catch it |
| State outside the code | Environment variables, databases, network services | Invisible | `always-run` for those tests, or the full suite |
| A test that depends on another one | A test passes only because an earlier test left a global, a cache entry or a row behind | Coverage cannot see shared state. A run points out a failure nothing in the change explains, and `impacta check-order TEST` finds the test it depends on by halving the tests before it; from then on selecting either runs both | Run `impacta check-order` when Impacta points one out; full runs in CI find the rest |
| Side effects at import time | Registering handlers when a module is imported | Changes are followed by the names they rebind; code run for its effect goes to the import graph, which is conservative | Usually covered; check `explain_selection` |
| Names reached by strings | `getattr(module, "LIMIT")`, a registry keyed by name | Following a rebound name finds code that reads it as a name or an attribute, not as a string | Add the test to `always-run`; full runs in CI catch it |

## What Impacta does to stay on the safe side

- Code that runs at import time is followed by the names it rebinds; when it does
  something names cannot describe, the file is handled through the import graph.
  New files and files a partial map does not know are handled there too.
- Packaging and pytest configuration changes run the full suite; a `conftest.py`
  change runs every test below it; a deleted module runs the full suite. A change to
  declared dependencies (pyproject `dependencies`, lock and requirements files) runs
  the full suite once the packages are actually installed: every run compares the
  installed packages with the map's.
- Code a test runs in a child process (`subprocess`, `multiprocessing` with spawn or
  forkserver, a server started by a fixture) is measured and attributed to that test,
  or to the tests using the fixture. A child made with fork (the default start method
  on Linux before Python 3.14) is not measured, because its pool can stop it at any
  moment: a test that forks counts as running every line of the project modules it
  had loaded, so any change to them selects it.
- In a monorepo, a package tracks the sibling packages installed in editable mode
  (a uv workspace, `pip install -e ../core`): a change there selects the tests that
  run it.
- The map compares file contents, not commits, so it stays correct on any branch and
  after a rebase. Tests a change affected that did not run stay pending until they
  run and pass, and a new Python or package version runs the full suite once.
- In CI, every full run checks what selection would have skipped and reports any
  failing test it would have missed.

## What is measured

On the benchmark (56 commits from five libraries and two applications, 141 injected
bugs that the suite detects, 32 of them spread over two or three lines), Impacta
missed none. Both applications are command line tools that keep their state in
SQLite and have suites of a few minutes at most. Web applications backed by a
database server, network calls and suites that take many minutes are not covered. The [benchmark
method](https://github.com/AnaseDouramane/Impacta/blob/main/bench/README.md) explains
how to run it on your own repositories, which is the measurement that matters.

## Other limits

- **Python and pytest only.** Other test runners and languages are out of scope.
- **Child processes run by another interpreter** (a separate virtual environment
  without Impacta) are not measured.
- **On Windows**, a process ended with `terminate()` cannot save what it ran: a
  multiprocessing child counts as running every line of the project modules the test
  had loaded, and a server a fixture stops that way is not attributed.
- **One coverage tracer at a time.** With `pytest-cov` (or `coverage run`) measuring
  the same run, Impacta still selects but cannot update its map for that run.
- **Overhead.** Building the map runs the suite with per-test coverage, which is slower
  than a plain run. Selected runs also record coverage to keep the map up to date.
- **Flaky tests** are detected (both outcomes on the same code) and flagged, not fixed.
