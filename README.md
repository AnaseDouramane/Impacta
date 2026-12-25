# Impacta

**Run only the tests your change affects.**

[![CI](https://github.com/AnaseDouramane/Impacta/actions/workflows/ci.yml/badge.svg)](https://github.com/AnaseDouramane/Impacta/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/impacta)](https://pypi.org/project/impacta/)
[![License](https://img.shields.io/github/license/AnaseDouramane/Impacta)](https://github.com/AnaseDouramane/Impacta/blob/main/LICENSE)

A pytest plugin for people, and coding agents, who run the tests all day and wait for
them every time.

```bash
pip install impacta
pytest --impacta
```

The first run runs every test and records which lines each one executes. From then on the
same command runs only the tests your changes can affect:

```text
$ pytest --impacta
impacta: 2 selected, 9 deselected; 1 file(s) changed since the last recorded run
..                                                                       [100%]
2 passed, 9 deselected in 0.02s
```

There is nothing to configure or rebuild: each run updates the record. Git is optional, and
uncommitted work counts. Python 3.11 or later.

## Does it miss failures?

Measured on seven projects it was never tuned on (jinja, cachetools, boltons, rich,
yamllint, csvkit, cookiecutter), by putting bugs in and checking that a test that fails is
among those selected. The share of the suite each tool runs, and the bugs it misses:

| | Source bugs and fixes (152) | Test-code edits (154) | Data 10 commits old (107) | Day to day (58) |
| --- | --- | --- | --- | --- |
| **Impacta** | **26.9%**, 0 missed | **29.3%**, 0 missed | **34.7%**, 0 missed | **5.5%**, 0 missed |
| [pytest-testmon](https://github.com/tarpas/pytest-testmon) | 30.9%, 0 missed¹ | 40.9%, 3 missed¹ | 72.3%, 0 missed¹ | 12.3%, 0 missed¹ |
| [pytest-picked](https://github.com/anapaulagomes/pytest-picked) | 4.6%, 86 missed | 8.2%, 25 missed | 7.0%, 39 missed | 0.0%, 58 missed |

¹ testmon stopped with an error on jinja, which leaves 9, 23, 3 and 4 changes out of its
counts.

An earlier round missed one of the test-code edits, which was fixed before this one. No miss
in 152 bugs means a miss rate below 2.5% with 95% confidence, not zero: keep a full run
somewhere, in CI or at night. How much you save depends on the project.
[Method and every number](https://github.com/AnaseDouramane/Impacta/blob/main/docs/validation.md) ·
[Compared with other tools](https://github.com/AnaseDouramane/Impacta/blob/main/docs/comparison.md)

## Works the way pytest does

- `-k`, `-m`, paths, `-x`, `--lf` and `pytest-xdist` work. Affected tests that a run leaves
  out are selected next time.
- `pytest-cov` measures the same run (Python 3.12 and later). When only some tests run, its
  report is of those, and `--cov-fail-under` waits for a full run.
- Failing tests run first, and again until they pass.
- A new Python or package version, or a change to the dependencies, runs every test once.
- Data files, templates and Python programs that a test starts count too.

```bash
impacta watch                        # rerun the affected tests on every save
impacta select                       # which tests your changes affect, and why
pytest --impacta --impacta-base=main # only the changes since a branch point
pytest --impacta-all                 # every test, and a new record
```

To always run this way, add `--impacta` to `addopts` in your pytest settings.

## With a coding agent

One line in the instructions of your agent (`AGENTS.md`, for example) is enough:

```text
Run the tests with `pytest --impacta`: it runs those your changes affect.
```

There is an [MCP server](https://github.com/AnaseDouramane/Impacta/blob/main/docs/mcp.md)
too, which gives each failure back as the failing line and the error.

## In CI

The [GitHub Action](https://github.com/AnaseDouramane/Impacta/blob/main/docs/ci.md) runs
the affected tests on pull requests and the whole suite on `main`, and reports any failure
that selection would have missed:

```yaml
- uses: AnaseDouramane/Impacta@v0.1.0
```

## Limits

- Python with pytest only.
- A test that depends on another one running first cannot be seen in what it executes;
  `impacta check-order` finds the pair, and they run together from then on.
- Modules loaded by a name built at run time, environment variables, databases and network
  services are not followed.
- On Python 3.11, add `--no-cov` for the record to be updated in a project that uses
  `pytest-cov`.

[Every known limit, and what to do about it](https://github.com/AnaseDouramane/Impacta/blob/main/docs/limitations.md).
If Impacta misses a failure, or runs far more than it should,
[please say so](https://github.com/AnaseDouramane/Impacta/issues).

## More

[Quickstart](https://github.com/AnaseDouramane/Impacta/blob/main/docs/quickstart.md) ·
[Settings](https://github.com/AnaseDouramane/Impacta/blob/main/docs/configuration.md) ·
[How it works](https://github.com/AnaseDouramane/Impacta/blob/main/docs/architecture.md) ·
[Examples](https://github.com/AnaseDouramane/Impacta/tree/main/examples) ·
[Benchmark](https://github.com/AnaseDouramane/Impacta/blob/main/bench/README.md) ·
[Changelog](https://github.com/AnaseDouramane/Impacta/blob/main/CHANGELOG.md)

To work on Impacta itself: `uv sync --all-extras`, then `uv run pytest`.

MIT license.
