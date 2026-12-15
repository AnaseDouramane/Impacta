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

The run used Impacta's code as of commit `ef01336`; nothing under `src/` has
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
then run again with new bugs (another seed) and the code frozen at `53a079d`:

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
