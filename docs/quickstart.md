# Quickstart

Five minutes from install to a run of only the tests your change affects. You need a
Python project tested with pytest, in a git repository.

## 1. Install

```bash
pip install impacta        # or: uv add --dev impacta
```

## 2. Tell Impacta where things are

If your package lives in `src/` and your tests in `tests/`, there is nothing to do.
Otherwise, in `pyproject.toml`:

```toml
[tool.impacta]
source-paths = ["mypackage"]
test-paths = ["tests"]
```

Add `.impacta/` to `.gitignore`: it holds the coverage map, which is local.

## 3. Record the coverage map

```bash
impacta map build
```

This runs your whole suite once, recording which lines each test executes. It takes
a little longer than a normal run. Rebuild it after large changes, or let CI keep it
fresh (see [CI](ci.md)).

## 4. Change something, then ask

Edit a function, then:

```bash
impacta select
```

```text
1 changed file(s) since HEAD, strategy: coverage+static
2 test(s) to run:
  tests/test_money.py::test_format_price  runs src/shop/money.py:6
  tests/test_checkout.py::test_receipt  runs src/shop/money.py:6
```

Every test comes with the reason it was selected. Changes to dependencies or to
`pyproject.toml` ask for the full suite instead; a changed `conftest.py` selects every
test below it.

## 5. Run them

```bash
impacta run                 # runs the selection and keeps the map up to date
pytest --impacta            # or straight from pytest
impacta run --base main     # compare with a branch instead of HEAD
impacta run --budget 60     # only the riskiest tests that fit in 60 seconds
```

## 6. See what it saved

```bash
impacta stats
```

## Next

- Run it in CI with the [GitHub Action](ci.md).
- Let your coding agent use it through [MCP](mcp.md).
- Data files, templates and fixtures: [the model layer](llm.md).
