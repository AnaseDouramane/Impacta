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
held-out projects, measured once with the code frozen and including 42 real bug
fixes undone, the gap is much smaller
([validation](validation.md)):

| Tool | Bugs caught | Tests run (mean) | Tests run (median) |
| --- | ---: | ---: | ---: |
| Impacta | 146/146 | 27.1% | 10.4% |
| pytest-testmon | 138/146 | 29.3% | 14.7% |
| pytest-picked | 63/146 | 4.4% | 0.0% |

testmon's misses are all on jinja, where it stops with an internal error. On the
six other projects both catch every bug; Impacta runs fewer tests on 98 of 138
bugs and more on 18, 27.7% of the suite on average against 31.0%. testmon runs
fewer on rich and cookiecutter. Treat the two as close, with Impacta somewhat
leaner, rather than one running half the tests of the other.

## Closest: pytest-testmon

testmon is the mature open-source tool for this in Python, and also builds on
coverage.py. If all you want is to rerun affected tests while you edit, it is a solid
choice. Impacta differs in how it handles code that runs at import time (above), and in
what it adds around the core idea:

- **Static analysis where coverage cannot see.** Module-level code is followed by the
  names it rebinds; new files and code run for its effect at import go to a static
  import graph instead of guessing. Every fallback says so in the reason.
- **Comparisons with a git ref.** Selection is "everything that changed since `main`",
  which is what a pull request needs, with the coverage map's own commit used for line
  numbers.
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
