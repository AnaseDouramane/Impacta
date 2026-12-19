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
- **Nothing to set up.** `pytest --impacta` records the map on its first run and
  keeps it up to date on every run after, in the same process. Changes are found by
  comparing file contents, so git is optional and uncommitted work counts.
- **Safety first.** Changes that can affect everything (dependencies, the Python
  version or pytest settings in `pyproject.toml`, lock files, an upgraded package in
  the environment) run the full suite; a changed `conftest.py` runs every test below
  it. A test a change affected keeps being selected until it has run and passed, even
  if you narrowed a run with `-k` or stopped it with `-x`.
  Every selected test comes with the reason it was selected.
- **Fast feedback.** Tests that failed last time run first, then new tests, then the
  rest from fastest to slowest. An optional time budget keeps the riskiest tests that fit.
- **Beyond Python.** A changed data file, template or fixture selects the tests seen
  reading it while they ran, however its path was built, and a file added to a folder
  selects the tests that listed it; code naming the file counts too. For what remains,
  an optional model layer can only add tests, never remove them. See [docs/llm.md](docs/llm.md).

## Results

**On projects it was never tuned on.** Seven held-out projects:
[jinja](https://github.com/pallets/jinja),
[cachetools](https://github.com/tkem/cachetools),
[boltons](https://github.com/mahmoud/boltons), [rich](https://github.com/Textualize/rich),
[yamllint](https://github.com/adrienverge/yamllint),
[csvkit](https://github.com/wireservice/csvkit) and
[cookiecutter](https://github.com/cookiecutter/cookiecutter). The code was frozen
before each run, every failure was confirmed by running it again with and without
the bug, and three kinds of change were measured:

| Change | Bugs | **Impacta** | pytest-testmon | pytest-picked |
| --- | ---: | ---: | ---: | ---: |
| Bugs in the source, and real bug fixes undone | 152 | **152 caught, 26.8% of tests** | 143 caught, 29.1% | 66 caught, 4.6% |
| Bugs in test code (fixtures, helpers, `conftest.py`) | 154 | **153 caught, 29.2%** | 128 caught, 34.8% | 129 caught, 8.2% |
| Source bugs, with a map 10 commits old | 107 | **107 caught, 34.5%** | 104 caught, 70.3% | 68 caught, 7.0% |

The one miss, an autouse fixture turned off, was fixed afterwards. No miss in 152
source bugs means a miss rate below 2.5% with 95% confidence, not zero. Picking the
same number of tests at random catches about half of them, so the selection is
informed, not just small; the median change runs 12% of the suite, and the tests
that fail come first, after a median 0.3% of the suite's time. A selection takes a
median 0.13 seconds. The [validation page](docs/validation.md) has the method, the
first round and what it found, and the
[held-out reports](bench/results-heldout-2/REPORT.md) every number.

**Against the most used plugins.** On the same held-out changes, the share of the test
suite each tool runs, and the bugs it lets through:

| | Source bugs and fixes (152) | Test-code edits (154) | Data 10 commits old (107) | Day to day, 20 commits (58) |
| --- | --- | --- | --- | --- |
| **Impacta** | **26.9%**, 0 missed | **29.3%**, 0 missed | **34.7%**, 0 missed | **5.5%**, 0 missed |
| pytest-testmon | 30.9%, 0 missed¹ | 40.9%, 3 missed¹ | 72.3%, 0 missed¹ | 12.3%, 0 missed¹ |
| pytest-picked | 4.6%, 86 missed | 8.2%, 25 missed | 7.0%, 39 missed | 0.0%, 58 missed |
| pytest-impacted | 67.2%, 2 missed | 86.4%, 1 missed | 66.2%, 0 missed | 48.4%, 0 missed |
| pytest-incremental | 75.6%, 0 missed | 89.9%, 8 missed | 83.0%, 0 missed | 48.2%, 0 missed |

¹ testmon could not run on jinja (an internal error while saving its data), which
leaves 9, 23, 3 and 4 changes out of its counts. Details in the
[fourth round](docs/validation.md#fourth-round-against-the-most-used-plugins).

**Day to day, with a map that keeps itself up to date.** Following the last 20
commits of each held-out project the way a developer works, with the map updated by
every run and never rebuilt, and two bugs put on each commit that changed source
code: 58 of 58 caught. On the 54 bugs testmon could run on, both caught every one;
Impacta ran 5.3% of the tests on average (median 0.6%), testmon 12.3% (median 1.4%).
After 20 commits the updated map matches one recorded from scratch to within a dozen
lines out of tens of thousands, all from tests that run different lines from one run
to the next. Selecting since the last run takes a median 0.06 to 0.2 seconds. See the
[third round](docs/validation.md#third-round-the-map-that-keeps-itself-up-to-date).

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

![Bugs caught against tests run, per strategy](bench/results-heldout-2/tradeoff.png)

Impacta's advantage over testmon in tests run shrinks from half the suite on the
development projects to a few points on the held-out ones: part of the earlier gap
came from those projects. It is widest with older maps and real fixes. The savings
depend on the project: from 1% of the tests on more-itertools to about half on
yamllint. The [method](bench/README.md) and the raw results are in [`bench/`](bench).

## Usage

```bash
pip install impacta
pytest --impacta
```

Until the next release reaches PyPI, install it from GitHub:
`pip install "impacta @ git+https://github.com/AnaseDouramane/Impacta"`.

That is all. The first run runs your tests as usual and records which lines each one
executes. Every run after that runs only the tests that the changes since the
previous run can affect, and folds what they executed back into the map, so it never
goes stale and never needs rebuilding. It works the way pytest does:

- `-k`, `-m`, paths and `-x` narrow a run as usual; affected tests left out are owed a
  run and are selected next time;
- `pytest-xdist` (`-n 4`) works, and so does `--lf`;
- failing tests run first, and keep running until they pass;
- with nothing affected, pytest exits with 0.

```bash
impacta watch                        # rerun the affected tests on every save
pytest --impacta-all                 # run everything and rebuild the map
pytest --impacta --impacta-base=main # only the changes since a branch point
pytest --impacta --impacta-env py312 # a separate map per environment (tox, CI matrix)
```

To make it the default, add `--impacta` to `addopts` in your pytest configuration.
When the Python version or an installed package changes, the next run runs every
test once (`check-environment = false` turns that off).

From the command line, with the reasons behind each choice:

```bash
impacta select             # the tests affected by your changes, and why
impacta select --base main # only the changes since a branch point
impacta run                # run them and keep the map up to date
impacta run --budget 60    # only the riskiest tests that fit in 60 seconds
impacta map status         # what the map knows, and how much changed since
impacta graph shop.money   # what a module imports, what depends on it, which tests reach it
impacta check-order TEST    # find the test TEST depends on, and run them together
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

None of it is needed: without `src` or `tests`, the project root is used.

```toml
[tool.impacta]
source-paths = ["src"]                # where your package lives
test-paths = ["tests"]
ignore = ["docs/*"]                   # changes that never need tests
always-run = ["tests/test_smoke.py"]  # run whenever anything changes
check-environment = true              # a new package version runs every test once
measure-children = true               # code tests run in subprocesses counts too
skip-dirs = ["tests/typing_cases"]    # never collected; default: pytest's norecursedirs
test-files = ["test_*.py", "check_*.py"]  # default: pytest's python_files
language = "python"                   # or "go" (preview)

[tool.impacta.llm]                    # optional, see docs/llm.md
enabled = false
```

## How it works

1. A small pytest plugin switches the coverage.py *context* to each test's node id,
   so every executed line is attributed to the test that ran it. Lines run at import
   time are kept apart. The map is a SQLite file in `.impacta/` that also keeps the
   project's files as it recorded them.
2. `select` diffs the files on disk against that copy, with git's diff algorithm, so
   changed line numbers match what the map recorded, with or without git. `--base`
   limits the result to files changed since a git ref.
3. Changed lines inside function bodies select the tests that ran them. A changed
   function signature selects the tests that run the function. Other code that
   runs at import time is followed by the names it rebinds to the functions and
   tests that read them. New files, and changes names cannot describe, go to the
   import graph, built with `ast` and cached by file content hash.
4. Rules widen the selection for changes neither method can trace, and the
   result is ordered by recent failures, novelty and duration.
5. After the run, the tests that ran replace their coverage, and every other test's
   lines are renumbered through the diff, so the map moves forward with the code.
   Tests the change affected but that did not run stay pending until they do.

## Limits

- Python with pytest, and Go with `go test` as an unmeasured [preview](docs/go.md).
- Imports done dynamically (`importlib.import_module`, plugins loaded by name)
  are not traced.
- Non-Python files are traced when a test reads them in its own process or code names
  them; a file only a child process reads is reported as untraced unless the optional
  model layer is enabled.
- A test whose outcome depends on another test running first (state left behind)
  cannot be seen in coverage. Impacta points out failures nothing in the change
  explains, and `impacta check-order` finds the pair so they always run together.
- With `pytest-cov` measuring the same run, Impacta still selects but cannot update
  its map (one coverage tracer at a time).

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
