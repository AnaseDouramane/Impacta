# Validation on unseen projects

The main benchmark has a weakness I had to admit: I improved Impacta by studying
its misses on those same eight repositories. Every rule added that way makes the
development numbers look better, whether or not it helps anywhere else. This page
describes a second measurement designed to remove that bias.

## Method

**Held-out repositories.** Seven projects were chosen before any result on them
existed, from popular Python projects whose suites run with pytest in under a
minute:

| Repository | Kind | Tests |
| --- | --- | ---: |
| jinja | library | ~910 |
| cachetools | library | ~500 |
| boltons | library | ~620 |
| rich | library | ~960 |
| yamllint | application | ~430 |
| csvkit | application | ~370 |
| cookiecutter | application | ~380 |

Three other candidates were dropped for setup reasons only, before any run:
toolz keeps its tests inside the package, python-dateutil collected no tests,
and isort's tests need `pkg_resources`. The manifest marks the chosen ones
`held-out = true`, and `run` skips them unless asked with `--set held-out`.

**Frozen code.** Impacta's code was committed before the held-out run, and the
summary records that commit. Nothing in `src/` changed between the run and the
results reported here. If a held-out miss leads to a fix later, the fix gets
measured on the development set; the held-out numbers stay as they were.

**Real bugs, not only injected ones.** Mutants are bugs the benchmark invents.
A fix commit is a bug someone actually wrote, together with a test written to
catch it. For a commit whose subject says it fixes something (*fix*, *bug*,
*regression*, *crash*, *broken*, *incorrect*, *wrong*) and that changes both
source files and tests:

1. Check out the fix and record the coverage map there.
2. Put the fixed source files back as they were before the fix, keeping the
   fix's tests. This is the regression: the old bug comes back into a project
   whose tests know about it.
3. Run the full suite: the tests that now fail are the ground truth.
4. Ask every strategy which tests to run for that change.

Up to eight fixes per repository are replayed, spread over the last 400
commits. A fix whose undoing makes no test fail (the subject said *fix* for a
typo, say) is counted as undetected and left out, like a surviving mutant.

**Time to the first failure.** A selection that catches the bug after running
90% of its tests is worse than one that catches it first. For each caught bug
the benchmark adds up the durations of the selected tests, in the order the
strategy runs them, until a failing test has run, and divides by the full
suite's time. Impacta runs recent failures first, then new tests, then the
fastest; the other tools and the full suite run in pytest's file order.

**Intervals.** With 140 bugs and no miss, the honest claim is not "never
misses": it is "misses less than about 2.7% of the time, with 95% confidence".
The report gives a Wilson interval for the miss rate and a bootstrap interval for
the mean share of tests run. The bootstrap resamples whole commits: bugs
injected into one commit share a coverage map and tend to be caught or missed
together, so treating them as independent would overstate the precision.

## Results

The run used Impacta's code as of commit `254b416`; nothing under `src/` has
changed since. 101 commits, 199 injected bugs (146 detected by the full suite,
counting 42 of 56 real fixes undone).

| Strategy | Bugs caught | Miss rate, 95% interval | Tests run, mean (95% interval) | Median |
| --- | ---: | ---: | ---: | ---: |
| **Impacta** | **146/146** | 0% to 2.6% | 27.1% (18.8% to 36.3%) | 10.4% |
| pytest-testmon | 138/146 | 2.8% to 10.4% | 29.3% (20.3% to 38.4%) | 14.7% |
| pytest-picked | 63/146 | 48.7% to 64.6% | 4.4% (2.5% to 6.4%) | 0.0% |
| Filename match | 103/146 | 22.7% to 37.3% | 7.2% (5.3% to 9.4%) | 4.8% |
| Random, same size as Impacta | 72/146 | 42.7% to 58.7% | 27.1% (18.3% to 36.8%) | 10.4% |
| Import graph only | 142/146 | 1.1% to 6.8% | 55.3% (45.5% to 65.4%) | 37.8% |

What this says, and what it does not:

- **No miss, but not "never misses".** The data are consistent with a miss rate
  up to 2.6%. The development set says the same (0 of 141, up to 2.7%).
- **testmon is close.** All eight of its misses are on jinja, where it stops with
  an internal error on a source file name without an extension: jinja compiles
  templates into code named `<template>`. On the six other projects both tools catch all 138 bugs. Impacta
  selects fewer tests on 98 of them and more on 18, for a mean of 27.7% of the
  suite against 31.0%, and a median of 10.5% against 16.8%. The intervals
  overlap: on unseen projects Impacta is somewhat leaner than testmon, not twice
  as lean as on the development set. Part of that earlier gap came from those
  projects.
- **Per project, it goes both ways.** Impacta runs less than half of testmon's
  share on boltons and cachetools, and more on rich (41.9% against 18.9%) and
  cookiecutter (25.1% against 20.4%).
- **Real bugs are easier than injected ones.** Undone fixes needed 15.7% of the
  suite on average (testmon 28.1% on the projects it runs on), against 31.7% for
  injected bugs. A fix touches code its new test runs directly, which a coverage
  map captures well. pytest-picked selects nothing for them by construction: no
  test file changed.
- **Failures come early.** Within Impacta's selection, the first failing test
  finishes after a median 0.2% of the full suite's time (90th percentile: 10%).
  Running everything in pytest's order takes 38%.
- **What remains costly.** For 82 of the 146 bugs, at least one changed file fell
  back to the import graph, almost always because the coverage map did not list
  it. Those selections ran 33.7% of the suite on average, against 18.6% for the
  64 answered from the map alone.

The full numbers are in the [held-out report](https://github.com/AnaseDouramane/Impacta/blob/main/bench/results-heldout/REPORT.md).

## Second round: test code and older maps

The first round only put bugs in the source, and always recorded the map just
before the change. Two common cases were left out: a change to test code (a
fixture, a helper, `conftest.py`), and a map last rebuilt a while ago. Measured on
the same held-out projects with the first round's code:

| Change | Impacta | testmon | pytest-picked |
| --- | ---: | ---: | ---: |
| Bugs in test code outside the tests | 123/147 (84%) | 115/147 | 116/147 |
| Source bugs, map 10 commits old | 102/104 | 100/104 | 65/104 |

One bug in six in test code went unnoticed. The cause was that the map measured
only the source: test code was handled by reading it, and that missed helper
classes, mixins imported with `from . import`, tests a class inherits, fixtures set
up once per session and tests defined under an `if`. With an older map, a test
added after the map was recorded was unknown to it.

What changed:

- The map measures the test directories too, so a changed helper or fixture
  selects the tests that ran it. A fixture wider than the function is set up once,
  inside the first test that needs it; its setup is recorded apart and given to
  every test that uses it.
- A change in a test class outside its tests runs the class as a whole, with the
  tests it inherits.
- Tests added after the map was recorded are selected; tests the change deleted are
  never asked for.
- The benchmark confirms every failure by running the test again with the bug and
  once without it. Two of the first round's misses were a flaky test
  (`test_brokenpipeerror` in rich fails about one run in six on clean code); a test
  id with the time in it had also looked like a test that stopped running.

These fixes were made by studying the development projects, where the same
measurement then found no miss in 129 test-code bugs. The held-out projects were
then run again with new bugs (another seed) and the code frozen at `db7e3fd`:

| Change | Bugs | Impacta | Tests run (mean / median) | testmon | pytest-picked |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source bugs and real fixes undone | 152 | **152** | 26.8% / 11.8% | 143 | 66 |
| Bugs in test code outside the tests | 154 | **153** | 29.2% / 12.2% | 128 | 129 |
| Source bugs, map 10 commits old | 107 | **107** | 34.5% / 19.8% | 104 | 68 |

The one miss: `autouse=True` turned into `autouse=False` on a fixture that cleaned
up after every test of its file. No test asks for an autouse fixture by name, so
following its name found none. Fixed afterwards: a fixture that was autouse before
the change now runs its whole file. That fix was checked on this one case, not by
another round.

The held-out projects have now been looked at twice, so they are less unseen than
they were: the second round's bugs are new, but the projects are not. The miss
rate intervals: below 2.5% for source bugs, 0.1% to 3.6% for test code, below 3.5%
with older maps. In tests run, the smallest set that contains a failing test is
6.4% of the suite on average; Impacta runs about four times that, a cost of
selecting by the lines each test ran rather than by what it checks.

Reports: [source](https://github.com/AnaseDouramane/Impacta/blob/main/bench/results-heldout-2/REPORT.md),
[test code](https://github.com/AnaseDouramane/Impacta/blob/main/bench/results-heldout-tests-2/REPORT.md),
[older maps](https://github.com/AnaseDouramane/Impacta/blob/main/bench/results-heldout-stale-2/REPORT.md).

## Third round: the map that keeps itself up to date

Impacta's map used to be recorded once and grow stale, its changed files handled
at file level until the next full build. It now moves forward with every run
(see [how it works](architecture.md#keeping-the-map-up-to-date)), and finds changes
by comparing file contents instead of asking git. Two questions follow: did the
rewrite change what Impacta selects, and does a map that is updated run after run,
and never rebuilt, stay safe?

**Same changes, new code.** The 152 source bugs and real fixes of the second round
were replayed with the new code: the same commits, the same bugs, the ground truth
already measured, and the previous code (the second round's, plus the fix it
found) selecting on the same machine for comparison.

| Project | Changes | Caught before | Caught now | Same selection | Tests run before | Tests run now | Selection time (median) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| boltons | 21 | 21 | 21 | 21 | 7.0% | 7.0% | 0.55 s |
| cachetools | 28 | 28 | 28 | 23 | 20.4% | 19.7% | 0.60 s |
| cookiecutter | 22 | 22 | 22 | 22 | 25.5% | 25.5% | 0.59 s |
| csvkit | 28 | 28 | 28 | 24 | 24.5% | 24.5% | 0.39 s |
| jinja | 9 | 9 | 9 | 9 | 15.7% | 15.7% | 0.40 s |
| rich | 11 | 11 | 11 | 11 | 42.1% | 42.1% | 1.13 s |
| yamllint | 33 | 33 | 33 | 33 | 48.8% | 48.8% | 0.67 s |
| **all** | **152** | **152** | **152** | **143** | **27.5%** | **27.4%** | **0.57 s** |

Every bug is still caught, and 143 of 152 selections are identical. The nine that
differ all come from one fix found on the way: a test inherited from another
class now runs in every class pytest runs it in. On cachetools the previous code
named the tests of a mixin, which pytest never collects, so they ran nothing;
the new code names the subclass that runs them (fewer ids in four selections,
40 more real tests in one). On csvkit a new test inherited by a subclass is now
selected there too, one test more in four selections. Neither had caused a miss
yet; both could have.
Selection takes about as long as before (0.57 s against 0.62 s here, measured
while other benchmarks shared the two cores, so both are slower than the 0.13 s
measured alone).

**Day to day, over real history.** The chain benchmark follows each project's
last 20 first-parent commits the way a developer would: the map is recorded once
at the start, then at each commit the selected tests run and update it, and it is
never rebuilt. After each commit that changed source code, two bugs are injected
on its changed lines and checked against the full suite, for Impacta and for
testmon, which updates its own data along the same history. At the end, a map
recorded from scratch is compared with the one updated all along.

| Project | Commits | Full runs | Tests run per commit (median) | Bugs | Impacta caught | Impacta tests run | testmon caught | testmon tests run | Lines the fresh map has and the updated one lacks |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| boltons | 20 | 1 | 0.7% | 23 | 23 | 0.8% | 23/23 | 1.3% | 0 of 38,731 |
| cachetools | 20 | 0 | 0.0% | 5 | 5 | 5.5% | 5/5 | 8.5% | 7 of 40,700 |
| cookiecutter | 20 | 8 | 0.0% | 0 | 0 | - | - | - | 12 of 34,582 |
| csvkit | 20 | 0 | 1.8% | 10 | 10 | 4.2% | 10/10 | 7.7% | 0 of 80,117 |
| jinja | 20 | 6 | 0.0% | 4 | 4 | 8.5% | could not run | - | 3 of 650,452 |
| rich | 20 | 5 | 4.5% | 9 | 9 | 5.5% | 9/9 | 8.8% | 0 of 282,845 |
| yamllint | 20 | 5 | 1.7% | 7 | 7 | 21.1% | 7/7 | 62.4% | 0 of 167,910 |

No bug was missed: 58 of 58, a miss rate below 6.2% with 95% confidence (a small
sample: 20 commits per project, and not every commit changes source code). On the
54 bugs testmon could run on, both caught every one; Impacta ran 5.3% of the tests
on average (median 0.6%), testmon 12.3% (median 1.4%), with the widest gap on
yamllint, 21% against 62%. The map moved forward at every commit (no update was
skipped), and selecting since the last run took a median 0.06 to 0.2 seconds.

After 20 commits, the updated map and one recorded from scratch agree on every line
for boltons, csvkit, rich and yamllint. Elsewhere the fresh map has a handful of
lines the updated one lacks, 3 to 12 of tens of thousands, all explained: tests that
run different lines from one run to the next (cachetools' random-replacement cache,
an async test under trio), a file a cookiecutter test creates and deletes as it
runs, and a module inside a zip archive. The chain also found two bugs, both fixed
before the numbers above: a test method inherited from a mixin was named by the
mixin, which pytest never runs, so `impacta run` failed on it; and a lone carriage
return, which Python counts as a line end, shifted line numbers when the map moved
forward. testmon stopped with an internal error on jinja's template files, so jinja
counts for Impacta only.

Reports: [replay](https://github.com/AnaseDouramane/Impacta/blob/main/bench/results-replay-2/REPORT.md),
[chain](https://github.com/AnaseDouramane/Impacta/blob/main/bench/results-chain/REPORT.md).

## Fourth round: against the most used plugins

The three pytest plugins for test selection that people download most are
pytest-testmon (about 8.8 million downloads a month), pytest-picked (1.3 million) and
pytest-incremental (226 thousand, last released four years ago); just behind it,
pytest-impacted (150 thousand, actively developed) follows imports the same way with
a newer graph, so it is here too. All five ran on the same changes of the held-out
projects: the second round's source bugs, real fixes undone, test-code edits and
older data, scored against the ground truth already measured, and a new day-to-day
chain with each tool keeping its own data up to date.

#### Bugs in source code and real fixes undone

152 changes on 7 projects.


| Tool | Caught | Miss rate (95%) | Tests run (mean) | Tests run (median) | Test time (mean) | Could not run |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Impacta | 152/152 | 0.0% to 2.5% | 26.9% | 11.8% | 29.4% | 0 |
| pytest-testmon | 143/143 | 0.0% to 2.6% | 30.9% | 16.8% | 34.2% | 9 |
| pytest-picked | 66/152 | 48.6% to 64.2% | 4.6% | 0.0% | 3.6% | 0 |
| pytest-impacted | 150/152 | 0.4% to 4.7% | 67.2% | 97.6% | 63.0% | 0 |
| pytest-incremental | 152/152 | 0.0% to 2.5% | 75.6% | 98.8% | 84.6% | 0 |

#### Edits to test code (fixtures, helpers, conftest)

154 changes on 7 projects.


| Tool | Caught | Miss rate (95%) | Tests run (mean) | Tests run (median) | Test time (mean) | Could not run |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Impacta | 154/154 | 0.0% to 2.4% | 29.3% | 12.2% | 33.6% | 0 |
| pytest-testmon | 128/131 | 0.8% to 6.5% | 40.9% | 26.1% | 45.7% | 23 |
| pytest-picked | 129/154 | 11.2% to 22.9% | 8.2% | 5.6% | 6.3% | 0 |
| pytest-impacted | 153/154 | 0.1% to 3.6% | 86.4% | 98.0% | 86.3% | 0 |
| pytest-incremental | 146/154 | 2.7% to 9.9% | 89.9% | 97.8% | 94.2% | 0 |

#### Map or tool data 10 commits old

107 changes on 7 projects.


| Tool | Caught | Miss rate (95%) | Tests run (mean) | Tests run (median) | Test time (mean) | Could not run |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Impacta | 107/107 | 0.0% to 3.5% | 34.7% | 19.8% | 36.2% | 0 |
| pytest-testmon | 104/104 | 0.0% to 3.6% | 72.3% | 94.2% | 70.5% | 3 |
| pytest-picked | 68/107 | 27.9% to 45.9% | 7.0% | 2.5% | 5.6% | 0 |
| pytest-impacted | 107/107 | 0.0% to 3.5% | 66.2% | 97.6% | 61.8% | 0 |
| pytest-incremental | 107/107 | 0.0% to 3.5% | 83.0% | 98.8% | 86.3% | 0 |

#### Day to day: 20 real commits, data updated by every run

58 changes on 6 projects.


| Tool | Caught | Miss rate (95%) | Tests run (mean) | Tests run (median) | Test time (mean) | Could not run |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Impacta | 58/58 | 0.0% to 6.2% | 5.5% | 0.6% | 7.1% | 0 |
| pytest-testmon | 54/54 | 0.0% to 6.6% | 12.3% | 1.4% | 15.7% | 4 |
| pytest-picked | 0/58 | 93.8% to 100.0% | 0.0% | 0.0% | 0.0% | 0 |
| pytest-impacted | 58/58 | 0.0% to 6.2% | 48.4% | 16.8% | 47.5% | 0 |
| pytest-incremental | 58/58 | 0.0% to 6.2% | 48.2% | 19.9% | 59.2% | 0 |

Every tool that catches every bug runs more of the suite than Impacta, in every
scenario: testmon comes closest on fresh data (31% of the tests against 27%) and
falls back to most of the suite when its data is older (72%), while the import-graph
tools run half the suite or more. pytest-picked runs little because it only
runs test files that changed, and misses most bugs in source code for the same
reason. testmon could not run on jinja at all.

How each tool was run, and what each miss is:
[the report](https://github.com/AnaseDouramane/Impacta/blob/main/bench/results-compare/REPORT.md).

## Fifth round: large suites

The earlier rounds used projects of up to a few thousand tests. This round ran
Impacta on four large suites that were never looked at while developing it:

- **pytest**: about 4,900 tests, many running pytest in a subprocess;
- **Sphinx**: about 2,400 tests that build folders of example documents;
- **SQLAlchemy**: about 29,000 tests, generated by its own plugin;
- **pylint**: about 2,900 tests, most reading Python and text files as data.

### Zero-configuration runs

Each project ran `pytest --impacta` with no settings, three times:
1. first run: the whole suite, recording the map;
2. no change;
3. a comment appended to a core module.

| Project | Plain suite | First run | Map | No change | Comment edit |
| --- | --- | --- | --- | --- | --- |
| pytest | 213 s | 329 s | 9 MB | 4 s | 4 s |
| Sphinx | 119 s | 222 s | 10 MB | 14 s | 12 s |
| SQLAlchemy | 384 s | 733 s | 116 MB | 19 s | 0 tests |
| pylint | 149 s | 239 s | 10 MB | 7 s | 7 s |

The "no change" runs only rerun the tests that already failed in the plain suite:
- Sphinx: 11 tests that need network access or LaTeX;
- SQLAlchemy: 87 mypy tests and example files;
- pytest and pylint: 1 test each.

The first run costs 50–90% more than the plain suite, the price of recording which
lines each test runs.

That table is after the fixes below. Before them:
- the SQLAlchemy map took 1.15 GB, and reading its coverage ran out of memory;
- a full run left 17,000 SQLAlchemy tests owed a run;
- appending a comment to `elements.py` selected 15,342 tests;
- pytest's documentation examples stayed owed a run forever;
- `impacta select` crashed on a test id containing `[/slashes/]`.

### Injected bugs

The benchmark of the earlier rounds ran on pytest, Sphinx and pylint: 2 commits
each, up to 3 mutants per commit. SQLAlchemy was left out: one commit takes
about an hour there.

Two kinds of mutants:
- **source**: in the source code the commits changed;
- **data**: a blanked line in a file the tests read (`--scope data`), such as a
  Sphinx test root or a pylint functional test.

| Project | Mutants | Detected by the suite | Caught by Impacta | Tests run (median) |
| --- | --- | --- | --- | --- |
| pytest, source | 5 | 4 | 4 | 45% |
| Sphinx, source | 3 | 3 | 3 | 1% |
| pylint, source | 4 | 4 | 4 | 4% |
| Sphinx, data | 6 | 2 | 2 | 29% |
| pylint, data | 6 | 6 | 6 | 50% |

The share of tests run includes the commit's own changes, not only the mutant.
On pytest, the changed lines are in assertion rewriting, which almost every test
runs. One Sphinx commit also edited `tests/roots/test-root/markup.txt`, which
every test using the default root builds (39% of the suite).

The data mutants found the last holes:

- A Sphinx test root (`tests/roots/test-footnotes/index.rst`) was taken for
  documentation, so its change selected nothing. The tests name that root
  `testroot='footnotes'`. Documents under the test paths are now test data, and a
  folder is also looked for without its `test-` prefix.
- A pylint functional file selected 75–90% of the suite. The folder name
  `functional` matched prose in source modules, which selected their importers.
  Fixes:
  - folder names now match only as strings or paths;
  - test data goes to the tests that name it;
  - of a test parametrized over the data files, only the case named after the
    file runs (`test_functional[match_class_pattern]`).

A file of test data that no code names goes to the test files beside it.

## Sixth round: child processes, frameworks, order and monorepos

The fifth round left four cases unmeasured. Each is now handled, and checked on
real projects.

### Child processes

A test that runs the project in a child process now records the lines the child
runs, under that test:
- `subprocess`;
- `multiprocessing` with spawn or forkserver, pools included;
- a server started by a fixture, recorded for the tests using the fixture.

coverage.py's start-up hook measures each Python child under the context of the
test that started it.

Three problems came up along the way:
- **Hang**: the first version also measured children made with fork, and pytest's
  own suite hung on a pool of forked workers. A pool stops its workers with SIGTERM,
  and the handler needed to save their data could leave one of them alive.
  Forked children are no longer measured: a test that forks counts as running every
  line of the project modules it had loaded. That selects more for that test, and
  never less. (Since then, on Python 3.12 and later, a forked child puts each line on
  disk as it runs, with nothing to save at the end, and is measured.)
- **Lost lines**: a pool worker stopped with SIGTERM while saving its data at exit
  left an empty file, about once in seven runs under load. A SIGTERM during the
  save now waits for it to finish: 0 lost in 45 runs.
- **Cost**: measuring children has a price. pytest's first run, which starts about a
  thousand Python children, goes from 329 s to 435 s. `measure-children = false`
  turns it off.

### Frameworks

Three projects built on frameworks whose "magic" could hide what a test runs:

| Project | Tests | What it exercises | Mutants caught | Tests run (median) |
| --- | --- | --- | --- | --- |
| Django REST framework | 1,700 | pytest-django, a database per test, templates | 5/5 | 50% |
| FastAPI | 5,300 | dependency injection, servers under test, anyio | 6/6 | 97% |
| LangChain core | 3,100 | pytest-asyncio, syrupy snapshots, a monorepo package | 9/9 | 11% |

The two high shares come from the commits themselves, not from the mutants:
- in FastAPI, both commits change code that runs at import time in the router,
  which every test loads;
- in Django REST framework, one commit adds templates named in a class-level table
  of the renderer.

What these projects showed, now fixed:
- a change to declared dependencies (`pyproject.toml`, lock and requirements files)
  ran every test, even before anything was installed. Every run now compares the
  installed packages with the map's, and runs everything only once they change;
- a run with nothing affected exited with "no tests collected" when syrupy put the
  status back;
- tests outside what pytest was asked to run (`pytest tests/unit_tests`) were
  counted as selected, and announced as owed on every run;
- a data file named inside a function selected every test importing the module.
  It now selects the tests that ran that line, and `rates.json` no longer matches
  `tax_rates.json`.

### Tests that depend on another test

Coverage cannot see state that one test leaves behind for another. The new
`impacta check-order TEST` finds the pair:
1. it runs the test alone, then after the tests before it;
2. when the outcome differs, it halves those tests until the one responsible is
   left (about 12 runs for 1,000 tests);
3. it records the pair: from then on, selecting either test runs both, in their
   usual order.

A run also points out failures that nothing in the change explains. On a project
where one test leaves a setting changed, a change to that test makes the other one
fail only in a full run. Impacta names it, and after `check-order` both run together.

### Monorepos

In a package of a monorepo, git gives paths relative to the repository, and
Impacta compared them with paths relative to the package. As a result, `--base`
and CI mode selected nothing at all there.

Paths are now rooted on the package. Sibling packages installed in editable mode
(a uv workspace, `pip install -e ../core`) are tracked too: a change in
`packages/core` selects the tests of `packages/app` that run it.

### Every earlier mutant, again

With the final code, every mutant of the fifth round and of this one was scored again:

| Set | Caught |
| --- | --- |
| pytest, Sphinx, pylint: source | 11/11 |
| Sphinx, pylint: data files | 8/8 |
| Django REST framework, FastAPI, LangChain core | 20/20 |
| The 152 mutants of the earlier rounds (seven projects) | 152/152 |

On those 152, the share of tests run is unchanged on four projects. It drops on
cookiecutter, from 25.5% to 18.3%, with the narrower data-file tracing. It rises
by one or two points on cachetools, csvkit and yamllint, whose tests run the
command line in subprocesses that are now measured.

## Seventh round: replaying real history

Each project's last commits are replayed in order, as a developer would make
them. At every commit Impacta and pytest-testmon pick tests with a map their own
earlier runs keep up to date, and the whole suite runs too, as the truth. Mutants
are injected on the lines each commit changed. Times cover everything a developer
waits for: picking the tests and running them, with measurement on. The numbers
were measured on December 24, 2026, after a series of fixes for changes that could
have left out a test. The runners are shared and their speed changes from one run to
the next, so times compare within a row, not with other rounds.

| Project | Tests | Commits | Real outcome changes | Missed (Impacta / testmon) | Mutants caught (Impacta / testmon) | Tests run, median (Impacta / testmon) | Time (full / Impacta / testmon) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| attrs | 1,432 | 50 | 0 | 0 / 0 | 3/3 / 3/3 | 0.6% / 1.2% | 425 s / 10 s / 32 s |
| boltons | 621 | 50 | 0 | 0 / 0 | 69/69 / 69/69 | 0.4% / 0.6% | 102 s / 36 s / 25 s |
| cachetools | 500 | 50 | 2 | 0 / 0 | 39/39 / 39/39 | 7.4% / 10.5% | 40 s / 33 s / 50 s |
| click | 3,629 | 50 | 0 | 0 / 0 | 50/50 / 50/50 | 1.4% / 3.2% | 248 s / 274 s / 243 s |
| cookiecutter | 383 | 50 | 4 | 0 / 0 | 6/6 / 6/6 | 1.0% / 4.2% | 94 s / 37 s / 26 s |
| csvkit | 371 | 50 | 1 | 0 / 0 | 25/25 / 25/25 | 2.4% / 7.5% | 255 s / 39 s / 44 s |
| django-rest-framework | 1,704 | 40 | 0 | 0 / 0 | 11/11 / 11/11 | 0.8% / 2.2% | 245 s / 76 s / 74 s |
| fastapi | 5,244 | 25 | 0 | 0 / 0 | 6/6 / 6/6 | 12.7% / 7.1% | 1708 s / 675 s / 258 s |
| flask | 494 | 15 | 0 | 0 / 0 | 7/7 / 7/7 | 0.8% / 4.5% | 20 s / 19 s / 26 s |
| humanize | 878 | 50 | 0 | 0 / 0 | 25/25 / 24/25 | 4.4% / 8.1% | 62 s / 28 s / 28 s |
| itsdangerous | 297 | 50 | 0 | 0 / 0 | 6/6 / 6/6 | 40.7% / 73.4% | 37 s / 13 s / 16 s |
| jinja | 911 | 50 | 0 | 0 / n/a | 19/19 / n/a | 2.4% / n/a | 124 s / 98 s / n/a |
| langchain-core | 3,121 | 40 | 0 | 0 / 0 | 7/7 / 7/7 | 1.7% / 3.2% | 768 s / 171 s / 82 s |
| marshmallow | 1,195 | 50 | 0 | 0 / 0 | 10/10 / 10/10 | 1.1% / 2.5% | 60 s / 28 s / 37 s |
| more-itertools | 775 | 50 | 0 | 0 / 0 | 45/45 / 45/45 | 0.7% / 0.9% | 1374 s / 99 s / 3385 s |
| pylint | 2,953 | 15 | 65 | 0 / 0 | 12/12 / 12/12 | 3.0% / 6.6% | 2663 s / 1672 s / 1205 s |
| pytest | 4,884 | 12 | 0 | 0 / 0 | 5/5 / 5/5 | 1.9% / 3.7% | 2926 s / 602 s / 594 s |
| rich | 981 | 50 | 9 | 0 / 0 | 33/33 / 31/33 | 2.5% / 2.3% | 228 s / 152 s / 102 s |
| sphinx | 2,428 | 15 | 0 | 0 / 0 | 3/3 / 3/3 | 0.3% / 0.1% | 1722 s / 317 s / 183 s |
| sqlalchemy | 29,116 | 2 | 0 | 0 / n/a | 0/0 / n/a | - / - | 760 s / 781 s / n/a |
| sqlite-utils | 1,648 | 50 | 0 | 0 / 0 | 57/57 / 57/57 | 0.7% / 16.2% | 428 s / 218 s / 274 s |
| yamllint | 432 | 50 | 0 | 0 / 0 | 16/16 / 16/16 | 4.4% / 81.6% | 331 s / 117 s / 172 s |

22 projects, 864 commits:

- Real outcome changes (regressions and fixes): 81. Missed by Impacta: 0; by testmon: 0.
- Mutants caught: Impacta 454 of 454; testmon 432 of 435 (it does not run on jinja and sqlalchemy).
- Every failing test selected, a stricter measure than catching the mutant: of the
  28,756 tests the mutants make fail, Impacta leaves out 70; testmon 3,072 of 27,672.
  67 of the 70 come from one click mutant that makes pytest itself end with an
  error, so every test counts as failing, also those the mutant does not touch. The
  version of December 20 left out 2,987 of 28,533.
- Fewer tests run than testmon on 17 of the 20 projects both run on; the exceptions are
  fastapi (12.7% against 7.1%), rich (2.5% against 2.3%) and sphinx (0.3% against 0.1%).
- Total time, faster than testmon on 9 of 20 projects, level on humanize, slower on 10;
  over the 20, 4,616 s against 6,856 s. That lead comes from more-itertools alone, where
  testmon reruns most of the suite: without it, 4,517 s against 3,471 s, so testmon is
  the faster one.
- Over every commit, Impacta takes 1.53 h against 4.06 h for the full suite (2.7 times faster).

The selections are more complete than those of December 20, and slower: that version
was 3.7 times faster than the full suite over 21 projects, and ran fewer tests on
several of them (rich 1.5%, yamllint 2.6%, fastapi 6.6%).

Where testmon is faster, and why:

- pylint, by 467 s. One commit accounts for 223 s of it: Impacta runs 1,221 tests,
  testmon 29. On most of the others Impacta runs about as many tests or more, and
  measuring every line they run costs more than testmon's lighter measurement.
- fastapi, by 417 s. Five commits change `__version__`, which 215 telemetry tests
  read, and Impacta runs them (38 to 49 s each time), because a test that reads a value
  must rerun when the value changes; testmon runs none. Three commits run almost the
  whole suite on both sides, where Impacta takes about 45 s more each time. One more
  runs the whole suite in Impacta (98 s) and nothing in testmon. On the one commit
  where the selections differ the other way, Impacta runs 365 tests in 41 s against
  testmon's 4,712 in 56 s.
- sphinx, by 134 s: one commit edits `tests/roots/test-root/markup.txt`, a data file
  many tests build their documentation from. Impacta runs 1,895 tests (129 s), testmon
  17 (7 s). testmon does not track data files; here that is luck, since the edit breaks
  no test, but the same blindness misses real failures elsewhere.
- langchain-core, by 89 s: a commit that only deletes a folder of generated
  documentation runs 2,782 tests, and two releases that change the version run 450 and
  483; testmon runs 2 each time.
- rich, by 50 s: three commits run 955, 461 and 461 tests against 7, 15 and 15. The
  others average less than a second each.
- click, by 31 s: a change to `pyproject.toml` runs the whole suite (12 s), and most
  other runs take a little longer.
- cookiecutter, by 11 s: two packaging changes run the whole suite (9 s in all).
- boltons, by 11 s: a fraction of a second on each run.
- pytest, by 8 s, and django-rest-framework, by 2 s: level, within the noise of a
  shared runner.

### Scale: 100,000 generated tests

| Run | Time | Peak memory | Result |
| --- | --- | --- | --- |
| Plain pytest | 162.30 s | 799 MB | 100000 passed |
| First `--impacta` (records the map) | 166.40 s | 1048 MB | 100000 passed |
| No change | 19.53 s | 1048 MB | 100000 deselected |
| One-line edit | 37.83 s | 1048 MB | 43 passed, 99957 deselected |

Map: 51.4 MB.

## A correction found on the way

Building the real-fix replay exposed a bug in the ground truth. pytest stops the
whole run when a test file fails to import, so a change that broke an import
looked like a change no test detects, and was left out of the results. Nine of
165 development mutants were affected. The suite now keeps going past such
errors (`--continue-on-collection-errors`), and a test that passed before and
no longer runs counts as failing. The held-out run uses the corrected ground
truth.

The same kind of error also made the benchmark unfair to the other tools: a test
file that failed to collect stopped testmon's and pytest-picked's selection, which
counted as selecting nothing. They now collect past such errors, and a file that
fails to collect counts as run, since it fails the tool's run too. Two held-out
commits were affected and were run again before the results above.
