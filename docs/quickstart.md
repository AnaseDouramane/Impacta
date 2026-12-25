# Quickstart

One minute from install to a run of only the tests your change affects. You need a
Python project tested with pytest. Git is optional.

## 1. Install and run

```bash
pip install impacta
# or: uv add --dev impacta
pytest --impacta
```

The first run runs every test, as usual, and records which lines each one executes
in `.impacta/` (add it to `.gitignore`: the map is local). It takes a little longer
than a normal run.

## 2. Change something, run again

Edit a function, then run the same command:

```text
$ pytest --impacta
impacta: 2 selected, 9 deselected; 1 file(s) changed since the last recorded run
..                                                                       [100%]
2 passed, 9 deselected in 0.04s
```

Each run updates the map with what its tests executed, so the next run counts the
changes since this one. There is nothing to rebuild. Failing tests run first and keep
running until they pass; tests a change affected that you left out with `-k` or a
path run next time.

To always run this way, add `--impacta` to `addopts`, or leave it running:

```bash
impacta watch               # rerun the affected tests on every save
```

## 3. See why

After an edit, before running the tests:

```bash
impacta select
```

```text
1 changed file(s) since the last recorded run, strategy: coverage+static
2 test(s) to run:
  tests/test_money.py::test_format_price  runs src/shop/money.py:6
  tests/test_checkout.py::test_receipt  runs src/shop/money.py:6
```

Every test comes with the reason it was selected. Changes to dependencies, to
`pyproject.toml` or to the installed packages ask for the full suite instead; a
changed `conftest.py` selects every test below it.

## 4. Configure, if you need to

Impacta looks for your code in `src/`, and in the rest of the project when there is
code outside it (`tools/`, `scripts/`), and for your tests in `tests/`; in the project
root when they do not exist. Otherwise, in `pyproject.toml`:

```toml
[tool.impacta]
source-paths = ["mypackage"]
test-paths = ["tests"]
```

Every setting is on [its own page](configuration.md). More ways to run:

```bash
impacta run --base main     # only the changes since a branch point
impacta run --budget 60     # only the riskiest tests that fit in 60 seconds
pytest --impacta --impacta-budget 60          # the same, from pytest
impacta select --python .venv/bin/python      # when the tests run in another environment
pytest --impacta-all        # every test, and a map rebuilt from scratch
impacta stats               # what selection has saved so far
```

## Next

- Run it in CI with the [GitHub Action](ci.md).
- Let your coding agent use it through [MCP](mcp.md).
- Data files, templates and fixtures: [the model layer](llm.md).
