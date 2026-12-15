# Changelog

All notable changes to Impacta are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). Before 1.0, a minor
version can change behaviour or configuration.

## [Unreleased]

### Changed

- Code that runs at import time (imports, constants, class attributes, decorators)
  is followed by the names a change rebinds, to the functions and tests that read
  them, instead of selecting every test that imports the module. On the benchmark
  the mean share of tests run fell from 51% to 26%, the median from 44% to 8%.
- An edit to a test file outside any test selects only the tests it reaches.
- A `pyproject.toml` change runs the full suite only when tests can see it
  (dependencies, Python version, entry points, build, pytest settings).
- A source file no test imported while the map was built selects nothing; maps
  record whether they come from a run of the whole suite.
- What depends on the language sits behind one interface, `impacta.languages`, with
  Python as its first implementation, chosen by a new `language` setting. Selection
  is unchanged.
- Go modules, as a preview: per-test coverage from `go test` binaries, the package
  graph from a small helper built with the local Go toolchain, and settings in
  `impacta.toml`. Not yet measured on a benchmark.

- The coverage map measures test code too: helpers, fixtures and `conftest.py`.
  A change there selects the tests that ran it, instead of a whole file or
  directory, and the setup of a session or module fixture, which runs once,
  counts for every test that uses it.
- Tests added after the map was recorded are selected: the map knows nothing of
  what they run.
- A test the change deleted is never asked for, so the run does not fail on it.

### Fixed

- Edits to test files could miss tests. Lines deleted outside the tests (from a
  fixture or a helper) were not looked at, so a deletion alone selected nothing; a
  helper method of a test class selected no test; and with a map older than the
  base, deleted lines were read in the wrong version of the file.
- Test helpers imported relatively (`from . import Mixin`), tests defined under an
  `if` or `try`, and Python files that tests use as data (found through the
  directory the tests name) were missed.
- Turning an autouse fixture off selected none of the tests it used to run.
- A change in a test class outside its tests runs the class as a whole, with the
  tests it inherits.
- A changed test helper (`tests/base.py`) selects the tests that import it.
- unittest test classes are recognised whatever their name.
- Projects without their own pytest configuration, inside a directory that has one:
  test ids no longer get that directory's prefix, so changed test files are selected.
- `source-paths = ["mypackage"]` in a flat layout: modules are named
  `mypackage.module`, so the import graph finds the tests that depend on them.

### Benchmark

- Seven projects, including two applications that keep their state in SQLite, and
  mutants that change two or three lines at once; results broken down by kind of
  project and size of change.
- pytest-testmon and pytest-picked measured on the same commits and bugs.
- Held-out validation on seven more projects, run once with the code frozen: real
  bug fixes undone as well as injected bugs, confidence intervals, and the time to
  the first failing test.
- A change that broke a test file's import was counted as undetected, and made
  the other tools look as if they selected nothing; both are fixed.

## [0.1.0] - 2026-12-06

First release meant for use on real projects.

### Added

- GitHub Action: affected tests on pull requests, full suite with a selection check
  on pushes, merge queues and schedules, coverage map cached per commit, sharding,
  pull request comments and job summaries (`impacta ci run`).
- `impacta stats`: test time saved so far.
- Python 3.14 support; tests on macOS and Windows.
- Releases published to PyPI from tags with trusted publishing.
- Documentation site: quickstart, CI and MCP guides, architecture, comparison with
  other tools, and known limits.
- `examples/`: GitHub Actions workflows, a pre-push hook and a sample configuration.

### Fixed

- On Python 3.14, coverage's default core recorded each line only for the first test
  that ran it; per-test coverage now uses the C tracer.
- A file in an encoding other than UTF-8 no longer breaks reading the diff.
- Failure locations use forward slashes on Windows too.

## [0.0.7] - 2026-12-01

### Added

- MCP server (`impacta mcp`, extra `impacta[mcp]`) with `select_tests`,
  `run_impacted_tests`, `explain_selection` and `map_status`, compact failure reports,
  timeouts and cancellation, and the last run as a resource.

## [0.0.6] - 2026-12-01

### Added

- Non-Python changes: classification, tracing by file name, and an optional model
  layer (extra `impacta[llm]`) that can only add tests, with caching and cost tracking.

## [0.0.5] - 2026-11-29

### Added

- Benchmark on real commit histories with injected bugs, baselines and miss analysis.
- Function signature changes select the tests that call the function.
- Edits inside a test file select only the edited tests.

## [0.0.4] - 2026-11-29

### Added

- Selection engine combining coverage and the import graph, full-suite rules,
  `always-run` and `ignore`, ordering by failures and duration, flaky test detection,
  time budgets, `impacta select`, `impacta run` and `pytest --impacta`.

## [0.0.3] - 2026-11-29

### Added

- Per-test coverage map in SQLite (`impacta map build`, `impacta map status`),
  incremental updates and pytest-xdist support.

## [0.0.2] - 2026-11-28

### Added

- Import graph and file-level test selection (`impacta graph`).

## [0.0.1] - 2026-11-26

### Added

- Project skeleton, CLI and configuration in `pyproject.toml`.

[Unreleased]: https://github.com/AnaseDouramane/Impacta/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/AnaseDouramane/Impacta/compare/v0.0.7...v0.1.0
[0.0.7]: https://github.com/AnaseDouramane/Impacta/compare/v0.0.6...v0.0.7
[0.0.6]: https://github.com/AnaseDouramane/Impacta/compare/v0.0.5...v0.0.6
[0.0.5]: https://github.com/AnaseDouramane/Impacta/compare/v0.0.4...v0.0.5
[0.0.4]: https://github.com/AnaseDouramane/Impacta/compare/v0.0.3...v0.0.4
[0.0.3]: https://github.com/AnaseDouramane/Impacta/compare/v0.0.2...v0.0.3
[0.0.2]: https://github.com/AnaseDouramane/Impacta/compare/v0.0.1...v0.0.2
[0.0.1]: https://github.com/AnaseDouramane/Impacta/releases/tag/v0.0.1
