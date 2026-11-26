# Contributing to Impacta

Thanks for your interest. Bug reports, ideas and pull requests are welcome.

## Setup

You need [uv](https://docs.astral.sh/uv/) and Python 3.11 or newer.

```bash
git clone https://github.com/AnaseDouramane/Impacta.git
cd Impacta
uv sync
uv run pre-commit install
```

## Before opening a pull request

Run the same checks as CI:

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```

- Add tests for new behaviour. Tests that need a project to analyse should use
  the `sample_project` fixture, which copies `tests/fixtures/sample_project`
  into a temporary directory.
- If you change what the sample project imports, update its
  `expected_graph.json` in the same commit.
- Keep pull requests focused on one change.

## Commit messages

Commits follow [Conventional Commits](https://www.conventionalcommits.org/):

```
feat(graph): resolve relative imports
fix(select): include tests for deleted modules
docs: explain the safety rules
```

Common types: `feat`, `fix`, `perf`, `refactor`, `test`, `docs`, `ci`, `chore`, `build`.

## Reporting a missed test

The most valuable bug report is a change where Impacta skipped a test that
would have failed. Please include the diff (or a minimal reproduction), the
test that was skipped, and the output of `impacta --version`.
