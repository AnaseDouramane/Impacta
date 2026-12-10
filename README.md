# Impacta

**Run only the tests your change affects.**

[![CI](https://github.com/AnaseDouramane/Impacta/actions/workflows/ci.yml/badge.svg)](https://github.com/AnaseDouramane/Impacta/actions/workflows/ci.yml)
[![Docs](https://github.com/AnaseDouramane/Impacta/actions/workflows/docs.yml/badge.svg)](https://anasedouramane.github.io/Impacta/)
[![PyPI](https://img.shields.io/pypi/v/impacta)](https://pypi.org/project/impacta/)
[![Python](https://img.shields.io/pypi/pyversions/impacta)](https://pypi.org/project/impacta/)
[![License](https://img.shields.io/github/license/AnaseDouramane/Impacta)](LICENSE)

**[Documentation](https://anasedouramane.github.io/Impacta/)** ·
[Quickstart](https://anasedouramane.github.io/Impacta/quickstart/) ·
[Benchmark](bench/results/REPORT.md) ·
[Changelog](CHANGELOG.md)

## The problem

Coding agents write code in seconds, then wait 30 to 60 minutes for CI to tell
them whether it works. Most teams still run every test on every change, so the
feedback loop gets slower as the test suite grows, and agents grow it fast.

Most of those tests have nothing to do with the change. A fix in a date helper
does not need the payment integration tests, but CI runs them anyway.

## What Impacta does

Impacta works out which tests can be affected by a change and runs only those,
locally, before the code is pushed.

- **Per-test coverage.** A coverage map records which lines each test executes.
  A change inside a function selects only the tests that run that function.
- **Names for import-time code.** Module-level code (imports, constants, class
  attributes, decorators) runs outside any test. Impacta finds the names a change
  rebinds and follows them to the code and tests that read them, across modules,
  helpers and fixtures.
- **Import graph.** Where neither can answer (new files, code run for its effect at
  import), Impacta falls back to the import graph and selects every test that
  imports the changed module, directly or not.
- **Safety first.** Changes that can affect everything (dependencies, the Python
  version or pytest settings in `pyproject.toml`, lock files) run the full suite; a
  changed `conftest.py` runs every test below it.
  Every selected test comes with the reason it was selected.
- **Fast feedback.** Tests that failed last time run first, then new tests, then the
  rest from fastest to slowest. An optional time budget keeps the riskiest tests that fit.
- **Beyond Python.** A changed data file, template or fixture selects the tests that
  reach the code naming it. For what nothing names, an optional model layer can only
  add tests, never remove them. See [docs/llm.md](docs/llm.md).

## Results

**On projects it was never tuned on.** Seven held-out projects, measured once with
the code frozen: [jinja](https://github.com/pallets/jinja),
[cachetools](https://github.com/tkem/cachetools),
[boltons](https://github.com/mahmoud/boltons), [rich](https://github.com/Textualize/rich),
[yamllint](https://github.com/adrienverge/yamllint),
[csvkit](https://github.com/wireservice/csvkit) and
[cookiecutter](https://github.com/cookiecutter/cookiecutter). 146 bugs that the full
suite detects: 104 injected into real commits, and 42 real bug fixes undone, each
brought back into a project whose tests were written to catch it.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) |
| --- | ---: | ---: | ---: |
| **Impacta** | **146/146 (100%)** | **27.1%** | **10.4%** |
| [pytest-testmon](https://github.com/tarpas/pytest-testmon) | 138/146 (94.5%) | 29.3% | 14.7% |
| [pytest-picked](https://github.com/anapaulagomes/pytest-picked) | 63/146 (43.2%) | 4.4% | 0.0% |
| Random tests, same number as Impacta | 72/146 (49.3%) | 27.1% | 10.4% |
| Test files named after the changed module | 103/146 (70.5%) | 7.2% | 4.8% |
| Import graph only | 142/146 (97.3%) | 55.3% | 37.8% |

No miss in 146 means a miss rate below 2.6% with 95% confidence, not zero. testmon's
eight misses are all on jinja, where it fails with an error of its own; on the other
six projects both tools catch all 138 bugs, and Impacta runs fewer tests on 98 of
them, more on 18 (mean 27.7% against 31.0%). The gap is widest on real fixes: 14.7%
of the suite against 28.1%. Impacta also orders what it selects (recent failures,
new tests, then the fastest), so the first failing test arrives after a median 0.2%
of the full suite's time, against 38% when running everything in pytest's order. The
[validation page](docs/validation.md) has the method and the
[held-out report](bench/results-heldout/REPORT.md) every number.

**On the projects used to develop it.** 56 commits from seven other projects
([click](https://github.com/pallets/click),
[humanize](https://github.com/python-humanize/humanize),
[marshmallow](https://github.com/marshmallow-code/marshmallow),
[more-itertools](https://github.com/more-itertools/more-itertools),
[flask](https://github.com/pallets/flask),
[sqlite-utils](https://github.com/simonw/sqlite-utils),
[llm](https://github.com/simonw/llm)), 141 injected bugs. Impacta's rules were
improved by studying its misses here, so these numbers are optimistic.

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) |
| --- | ---: | ---: | ---: |
| **Impacta** | **141/141 (100%)** | **26.1%** | **8.3%** |
| pytest-testmon | 140/141 (99.3%) | 50.0% | 51.4% |
| pytest-picked | 122/141 (86.5%) | 24.3% | 13.3% |
| Random tests, same number as Impacta | 73/141 (51.8%) | 26.1% | 8.3% |

![Bugs caught against tests run, per strategy](bench/results-heldout/tradeoff.png)

Picking the same number of tests at random misses half of the bugs, so the selection
is informed, not just small. testmon's lead in tests run shrinks from half the suite
on the development projects to a few points on the held-out ones: part of the
earlier gap came from those projects, not from Impacta. The savings depend on the
project: from 1% of the tests on more-itertools to 49% on yamllint. The [method](bench/README.md) and the raw
results are in [`bench/`](bench).

## Usage

```bash
pip install impacta
```

Record the coverage map once (and again after large changes):

```bash
impacta map build          # run the suite, record which lines each test runs
impacta map status         # how fresh the map is
```

Then, while you work:

```bash
impacta select             # the tests affected by your changes since HEAD, and why
impacta select --base main # since a branch point instead
impacta run                # run them and keep the map up to date
impacta run --budget 60    # only the riskiest tests that fit in 60 seconds
impacta graph shop.money   # what a module imports, what depends on it, which tests reach it
```

Or straight from pytest:

```bash
pytest --impacta                    # deselect the tests your changes cannot affect
pytest --impacta --impacta-base=main
```

`impacta select --json` and `--paths-only` give output for scripts.

In CI, the GitHub Action runs only the affected tests on pull requests, the full
suite on `main`, and checks on every full run whether selection would have missed a
failure. See [docs/ci.md](docs/ci.md).

For coding agents there is an MCP server (`pip install "impacta[mcp]"`, then
`impacta mcp`): agents call `select_tests` and `run_impacted_tests` and get
failures back as the failing line and the error. See [docs/mcp.md](docs/mcp.md).

Ready-to-copy workflows, a pre-push hook and a sample configuration are in
[`examples/`](examples).

## Configuration

Settings live in `pyproject.toml`:

```toml
[tool.impacta]
source-paths = ["src"]                # where your package lives
test-paths = ["tests"]
ignore = ["docs/*"]                   # changes that never need tests
always-run = ["tests/test_smoke.py"]  # run whenever anything changes
language = "python"                   # or "go" (preview)

[tool.impacta.llm]                    # optional, see docs/llm.md
enabled = false
```

## How it works

1. `map build` runs the suite with a small pytest plugin that switches the
   coverage.py *context* to each test's node id, so every executed line is
   attributed to the test that ran it. Lines run at import time are kept apart.
   The map is a SQLite file in `.impacta/`, stamped with the commit it was built on.
2. `select` diffs the working tree against the map's commit, so changed line
   numbers match what the map recorded, and limits the result to files changed
   since `--base`.
3. Changed lines inside function bodies select the tests that ran them. A changed
   function signature selects the tests that run the function. Other code that
   runs at import time is followed by the names it rebinds to the functions and
   tests that read them. New files, and changes names cannot describe, go to the
   import graph, built with `ast` and cached by file content hash.
4. Rules widen the selection for changes neither method can trace, and the
   result is ordered by recent failures, novelty and duration.

## Limits

- Python with pytest, and Go with `go test` as an unmeasured [preview](docs/go.md).
- Imports done dynamically (`importlib.import_module`, plugins loaded by name)
  are not traced.
- Non-Python files are traced when code names them; the rest are reported as
  untraced unless the optional model layer is enabled.
- The map reflects the code it was built on. After many changes, rebuild it.

The full list of known false negatives, and what to do about each, is in
[the docs](https://anasedouramane.github.io/Impacta/limitations/).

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
