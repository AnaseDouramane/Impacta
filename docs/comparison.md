# Compared with other tools

Test selection is not a new idea. This page says where Impacta sits, so you can pick
what fits. Corrections are welcome: tools change, and this page was written in
December 2026.

| Tool | How it decides | Where it runs | Granularity |
| --- | --- | --- | --- |
| **Impacta** | Per-test coverage, plus the import graph and rules for what coverage cannot see | Locally, CI, coding agents (MCP); open source | Test function for code in function bodies, test file otherwise |
| [pytest-testmon](https://github.com/tarpas/pytest-testmon) | Dependencies between tests and executed code, collected with coverage.py | Locally and CI; open source pytest plugin | Changed files and methods |
| [pytest-picked](https://github.com/anapaulagomes/pytest-picked) | Runs the test files that git reports as changed | Locally; open source pytest plugin | Changed test files only |
| [Datadog Test Impact Analysis](https://docs.datadoghq.com/tests/test_impact_analysis/) | Code coverage collected through Datadog's tracer | CI, as part of Datadog | Tests, per commit |
| [Codecov Automated Test Selection](https://docs.codecov.com/docs/automated-test-selection) | Per-test coverage labels plus static analysis, in beta for Python | CI, with a Codecov account | Tests |
| Build systems: Bazel, Pants, Nx (`affected`) | The build graph declared or inferred for each target | CI and locally | Targets or packages |

## Day to day, next to pytest-testmon

pytest-testmon is the closest tool, and the one most Python developers know, so here
is how the two compare as pytest plugins. The testmon column comes from its
[documentation](https://testmon.org) and its list of options.

| | Impacta | pytest-testmon |
| --- | --- | --- |
| Set up | `pytest --impacta`; the first run records | `pytest --testmon`; the first run records |
| Data kept up to date by every run | yes | yes |
| Needs git | no (git's diff algorithm is used when installed) | no |
| Uncommitted changes | counted | counted |
| Failing tests | run first, and again until they pass | run again until they pass |
| With `-k`, a node id or `--lf` | still selects within what you asked for; affected tests left out run next time | selection is turned off (`--testmon-noselect` is forced) |
| A run stopped by `-x` | tests it never reached run next time | |
| New Python or package version | runs the full suite once; `--impacta-env` keeps separate maps | separate data per environment with `--testmon-env` |
| With `pytest-cov` | both measure, branches included; `--cov-fail-under` is left for full runs (Python 3.12 and later) | both measure, but it stops with an error when branch coverage is on (2.4.2) |
| Under `coverage run` | both measure (Python 3.12 and later) | selects, without collecting (`--testmon-nocollect` is forced) |
| Rerun on save | built in: `impacta watch` | with pytest-watch |
| Why a test was selected | every test comes with its reason | |
| Code at import time (imports, constants, decorators) | followed by the names it rebinds | the whole module counts as changed |
| Test code (fixtures, helpers, `conftest.py`) | line by line; a changed `conftest.py` runs its directory | |
| Data files, templates | traced to the code that names them; optional model layer | |
| CI | GitHub Action; full runs check what selection would have missed | carry `.testmondata` between jobs, or testmon.net |
| Coding agents | MCP server | |
| Languages | Python | Python |

Blank cells are features the testmon documentation does not describe; tell us if it
has them.

## Measured

The [benchmark](https://github.com/AnaseDouramane/Impacta/blob/main/bench/README.md)
runs pytest-testmon and pytest-picked on the same 56 commits and the same 141 injected
bugs as Impacta, each as a pytest plugin in the project's own environment.

| Tool | Bugs caught | Tests run (mean) | Tests run (median) |
| --- | ---: | ---: | ---: |
| Impacta | 141/141 | 26.1% | 8.3% |
| pytest-testmon | 140/141 | 50.0% | 51.4% |
| pytest-picked | 122/141 | 24.3% | 13.3% |

Impacta ran about half as many tests as testmon on average, and missed none; testmon
missed one, on click. Per project Impacta ran fewer tests everywhere but on flask,
where one commit produced a single usable bug:

| Project | Impacta | pytest-testmon |
| --- | ---: | ---: |
| more-itertools | 0.9% | 65.5% |
| humanize | 11.0% | 36.6% |
| llm | 16.0% | 43.7% |
| click | 33.1% | 34.6% |
| sqlite-utils | 42.3% | 54.7% |
| marshmallow | 56.3% | 64.1% |

Most of the difference is in changes to code that runs at import time: an added import,
a new constant, a changed class attribute, a new function added next to its tests.
Impacta follows the names such a change rebinds to the code and tests that read them
([how](architecture.md#import-time-changes-by-name)), and narrows an edited test file to
the tests the edit reaches. pytest-picked is cheap and
catches what the commit's own test changes reach: 86% of the bugs here, because most
commits also edit a test. Recording costs about the same for both coverage tools, one
extra run of the suite with tracing. The sample is small; the
[report](https://github.com/AnaseDouramane/Impacta/blob/main/bench/results/REPORT.md)
has the numbers per project.

### On projects Impacta was not tuned on

The numbers above come from the projects used to develop Impacta. On seven
held-out projects, with the code frozen, new bugs and every failure confirmed by a
rerun ([validation](validation.md)):

| Change | Bugs | Impacta | testmon | pytest-picked |
| --- | ---: | ---: | ---: | ---: |
| Source bugs and real fixes undone | 152 | 152, 26.8% of tests | 143, 29.1% | 66, 4.6% |
| Bugs in test code outside the tests | 154 | 153, 29.2% | 128, 34.8% | 129, 8.2% |
| Source bugs, map 10 commits old | 107 | 107, 34.5% | 104, 70.3% | 68, 7.0% |

testmon's source misses are all on jinja, where it stops with an internal error.
On fresh maps and source changes the two run a similar share of the suite; Impacta
is clearly ahead on test code and when the map is older, where testmon reruns most
of the suite.


### Against the four most used plugins

pytest-testmon, pytest-picked, pytest-incremental and pytest-impacted, on the same
held-out changes ([fourth round](validation.md#fourth-round-against-the-most-used-plugins)):
the share of the suite each runs, and the bugs it misses.

| | Source bugs and fixes | Test-code edits | Data 10 commits old | Day to day |
| --- | --- | --- | --- | --- |
| Impacta | 26.9%, 0 of 152 | 29.3%, 0 of 154 | 34.7%, 0 of 107 | 5.5%, 0 of 58 |
| pytest-testmon | 30.9%, 0 of 143 | 40.9%, 3 of 131 | 72.3%, 0 of 104 | 12.3%, 0 of 54 |
| pytest-picked | 4.6%, 86 of 152 | 8.2%, 25 of 154 | 7.0%, 39 of 107 | 0.0%, 58 of 58 |
| pytest-impacted | 67.2%, 2 of 152 | 86.4%, 1 of 154 | 66.2%, 0 of 107 | 48.4%, 0 of 58 |
| pytest-incremental | 75.6%, 0 of 152 | 89.9%, 8 of 154 | 83.0%, 0 of 107 | 48.2%, 0 of 58 |

testmon's counts leave out jinja, where it could not run.

### Day to day, over real history

Both tools keep their data up to date as you work, so the fairest comparison
follows real history with neither ever rebuilding: the last 20 commits of each
held-out project, two bugs put on each commit that changed source code
([chain benchmark](validation.md#third-round-the-map-that-keeps-itself-up-to-date)).
On the 54 bugs testmon could run on, both caught all of them; Impacta ran 5.3% of
the tests on average (median 0.6%), testmon 12.3% (median 1.4%). The gap was widest
on yamllint (21% against 62%). On jinja testmon stopped with an internal error on
template files, where Impacta caught its 4 bugs too.

## Closest: pytest-testmon

testmon is the mature open-source tool for this in Python, and also builds on
coverage.py. Impacta now works the way it does day to day (`pytest --impacta`, data
kept up to date by every run, no git needed, failing tests rerun), and differs in how
it handles code that runs at import time (above), and in what it adds around the core
idea:

- **Static analysis where coverage cannot see.** Module-level code is followed by the
  names it rebinds; new files and code run for its effect at import go to a static
  import graph instead of guessing. Every fallback says so in the reason.
- **Comparisons with a git ref.** Besides every change since the last run, selection
  can be "everything that changed since `main`", which is what a pull request needs.
- **Narrowed runs stay safe.** With `-k`, a path or `-x`, selection keeps working
  within what you asked for, and the affected tests you left out run next time.
- **Explanations.** Every selected test says why it was picked; `explain_selection`
  says why one was not.
- **Rules and non-code files.** Dependencies and `conftest.py` changes widen the
  selection; data files and templates are traced to the code that names them.
- **CI and agents.** A GitHub Action with a cached map, sharding and a selection check
  on every full run, and an MCP server for coding agents.
- **A published benchmark** with injected bugs, so the miss rate is measured, not
  assumed, for Impacta and for testmon.

## Hosted services

Datadog and Codecov sell or include test selection as part of a larger platform. They
are worth it if you already use that platform: no local setup, history across many
runs, dashboards. Impacta keeps everything in a SQLite file in your repository and
needs no account. Datadog's documentation is candid about limits that apply to any
coverage-based tool, including Impacta: changes to library dependencies and to data
files used by data-driven tests are not detected from coverage alone. Impacta handles
those two with rules and name tracing, which is part of why it errs towards running more.

## Build systems

Bazel, Pants and Nx know the dependency graph because you declare it (or they infer
it). Their unit is a target or a package: a change anywhere in a package reruns all of
its tests. That is coarser than per-test coverage, but exact about what the build
system knows. In a monorepo that already uses one of them, use that first; Impacta can
still narrow the tests inside a package.

## When not to use Impacta

- Your suite runs in a minute: selection will not save much.
- Tests depend on state that code does not show: external services, databases seeded
  by scripts, environment variables. Run those with `always-run`, or run the full suite.
- You need a guarantee rather than evidence. Keep the full suite before merging; that
  is what the CI integration does by default.
