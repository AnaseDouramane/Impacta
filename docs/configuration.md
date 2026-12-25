# Settings

None of these is needed. They live in `pyproject.toml`; in an `impacta.toml` at the root of
the project the same keys go without the `[tool.impacta]` line.

```toml
[tool.impacta]
always-run = ["tests/test_smoke.py"]
ignore = ["docs/*"]
```

| Setting | Default | Meaning |
| --- | --- | --- |
| `source-paths` | `["src"]`, with the project root when there is code outside it; the root without a `src` | Where your code lives |
| `test-paths` | pytest's `testpaths`, then `["tests"]`, then the root | Where your tests live |
| `ignore` | `[]` | Changes to these files (patterns) never need tests |
| `always-run` | `[]` | Tests run whenever anything changes, for what selection cannot see |
| `skip-dirs` | pytest's `norecursedirs` | Folders tests are never collected from |
| `test-files` | pytest's `python_files` | Names of the files that hold tests |
| `check-environment` | `true` | A new Python or package version runs every test once |
| `measure-children` | `true` | What tests run in other Python processes counts too |
| `environment` | `""` | Name of a separate map, for a suite run in several environments; `--impacta-env` and `IMPACTA_ENV` set it too |
| `store-dir` | `".impacta"` | Where the map is kept: add it to `.gitignore` |

The optional model layer has [its own settings](llm.md), under `[tool.impacta.llm]`.

`IMPACTA_COVERAGE_CORE=ctrace` in the environment records with coverage.py's tracer on
Python 3.12 and later too. It is slower and leaves no room for `pytest-cov`, so it is only
of use when another tool needs `sys.monitoring` for itself.
