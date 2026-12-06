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

## Closest: pytest-testmon

testmon is the mature open-source tool for this in Python, and also builds on
coverage.py. If all you want is to rerun affected tests while you edit, it is a solid
choice. Impacta differs in what it adds around the core idea:

- **A second source of evidence.** When coverage cannot answer (module-level code,
  new files, files no test ran yet), Impacta falls back to a static import graph
  instead of guessing, and says so in the reason.
- **Comparisons with a git ref.** Selection is "everything that changed since `main`",
  which is what a pull request needs, with the coverage map's own commit used for line
  numbers.
- **Explanations.** Every selected test says why it was picked; `explain_selection`
  says why one was not.
- **Rules and non-code files.** Dependencies and `conftest.py` changes widen the
  selection; data files and templates are traced to the code that names them.
- **CI and agents.** A GitHub Action with a cached map, sharding and a selection check
  on every full run, and an MCP server for coding agents.
- **A published benchmark** with injected bugs, so the miss rate is measured, not assumed.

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
