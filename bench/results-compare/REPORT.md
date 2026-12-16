# Impacta against the most used test selection plugins

Run with `python -m impacta_bench compare source=bench/results-heldout-2 tests=bench/results-heldout-tests-2 stale=bench/results-heldout-stale-2 --out bench/results-compare` and `python -m impacta_bench --results-dir bench/results-chain-5 chain --set held-out --steps 20 --mutants 2 --seed 1`.

### Bugs in source code and real fixes undone

152 changes on 7 projects.


| Tool | Caught | Miss rate (95%) | Tests run (mean) | Tests run (median) | Test time (mean) | Could not run |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Impacta | 152/152 | 0.0% to 2.5% | 26.9% | 11.8% | 29.4% | 0 |
| pytest-testmon | 143/143 | 0.0% to 2.6% | 30.9% | 16.8% | 34.2% | 9 |
| pytest-picked | 66/152 | 48.6% to 64.2% | 4.6% | 0.0% | 3.6% | 0 |
| pytest-impacted | 150/152 | 0.4% to 4.7% | 67.2% | 97.6% | 63.0% | 0 |
| pytest-incremental | 152/152 | 0.0% to 2.5% | 75.6% | 98.8% | 84.6% | 0 |

### Edits to test code (fixtures, helpers, conftest)

154 changes on 7 projects.


| Tool | Caught | Miss rate (95%) | Tests run (mean) | Tests run (median) | Test time (mean) | Could not run |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Impacta | 154/154 | 0.0% to 2.4% | 29.3% | 12.2% | 33.6% | 0 |
| pytest-testmon | 128/131 | 0.8% to 6.5% | 40.9% | 26.1% | 45.7% | 23 |
| pytest-picked | 129/154 | 11.2% to 22.9% | 8.2% | 5.6% | 6.3% | 0 |
| pytest-impacted | 153/154 | 0.1% to 3.6% | 86.4% | 98.0% | 86.3% | 0 |
| pytest-incremental | 146/154 | 2.7% to 9.9% | 89.9% | 97.8% | 94.2% | 0 |

### Map or tool data 10 commits old

107 changes on 7 projects.


| Tool | Caught | Miss rate (95%) | Tests run (mean) | Tests run (median) | Test time (mean) | Could not run |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Impacta | 107/107 | 0.0% to 3.5% | 34.7% | 19.8% | 36.2% | 0 |
| pytest-testmon | 104/104 | 0.0% to 3.6% | 72.3% | 94.2% | 70.5% | 3 |
| pytest-picked | 68/107 | 27.9% to 45.9% | 7.0% | 2.5% | 5.6% | 0 |
| pytest-impacted | 107/107 | 0.0% to 3.5% | 66.2% | 97.6% | 61.8% | 0 |
| pytest-incremental | 107/107 | 0.0% to 3.5% | 83.0% | 98.8% | 86.3% | 0 |

### Day to day: 20 real commits, data updated by every run

58 changes on 6 projects.


| Tool | Caught | Miss rate (95%) | Tests run (mean) | Tests run (median) | Test time (mean) | Could not run |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Impacta | 58/58 | 0.0% to 6.2% | 5.5% | 0.6% | 7.1% | 0 |
| pytest-testmon | 54/54 | 0.0% to 6.6% | 12.3% | 1.4% | 15.7% | 4 |
| pytest-picked | 0/58 | 93.8% to 100.0% | 0.0% | 0.0% | 0.0% | 0 |
| pytest-impacted | 58/58 | 0.0% to 6.2% | 48.4% | 16.8% | 47.5% | 0 |
| pytest-incremental | 58/58 | 0.0% to 6.2% | 48.2% | 19.9% | 59.2% | 0 |


## How each tool was run

All five ran on the same commits and the same changes, on the seven held-out projects
(boltons, cachetools, cookiecutter, csvkit, jinja, rich, yamllint), whose code Impacta
was never tuned on. The ground truth is the full suite's: the tests that fail (or
disappear) with the change and pass without it, failures confirmed by a second run.

- **Impacta**, current code, map recorded at the same commit as the other tools' data.
- **pytest-testmon 2.4.2** and **pytest-picked 0.5.1**: the selections the second round
  recorded on these exact changes (pinned versions, same commits).
- **pytest-impacted 0.47.3**: given every change since the parent, committed or not
  (its branch mode leaves uncommitted work out, so the checkout is moved to the parent
  first), with `--impacted-module` set to the project's package and
  `--impacted-tests-dir` to its tests.
- **pytest-incremental 0.6.0**: state recorded at the map's commit, watching the
  package and the tests (watching only the package, it stops with a `KeyError`).

Each tool's selection is read from `pytest --collect-only` with its plugin on and the
others off. "Tests run" counts individual tests; "test time" the share of the suite's
time they take. "Could not run": testmon stops with an internal error on jinja while
saving its data (template files without an extension), every time.

In the day-to-day chain, every tool keeps its own data up to date along the same 20
commits: Impacta and testmon run their selection at each commit, pytest-incremental
runs `pytest --inc`, and picked and pytest-impacted look at the changes since the last
run. The bugs there are on source lines, which pytest-picked never selects for: it
only runs test files that changed.

## What the misses are

- **pytest-picked** runs only test files that changed, so a bug in source code is
  caught only when the same commit also edited a test that reaches it.
- **pytest-impacted**, 2 source changes on cookiecutter: its extensions are loaded by
  name (a string handed to Jinja), which an import graph cannot follow, so no test
  was selected. 1 test-code change on yamllint: see below.
- **pytest-testmon**, 3 test-code changes: a constant in a cookiecutter test module,
  a deleted statement in a yamllint test helper, and one edit to
  `tests/test_spec_examples.py` (below).
- **pytest-incremental**, 8 test-code changes, and pytest-impacted's 1, all in yamllint's
  `tests/test_spec_examples.py`, which generates its tests at import: the bug changes
  their names, so 93 tests disappear instead of failing. The tools that ran that file
  ran the renamed tests, which pass. Impacta names the tests it selects, and now says when a selected test
  no longer exists ("3 selected test(s) no longer exist: ..."), so the disappearance
  is reported instead of passing silently.

Selecting took a median 0.25 s for Impacta (the selection alone), 0.51 s for testmon,
0.32 s for picked, 1.29 s for pytest-impacted and 0.69 s for pytest-incremental (a
`pytest --collect-only` run with the plugin, so including pytest's start and
collection).
