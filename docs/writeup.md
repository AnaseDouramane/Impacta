# Running a quarter of the tests and missing nothing: what a benchmark taught me

*Anase Douramane, December 2026*

Coding agents changed where the time goes in a pull request. Writing the change takes
seconds; waiting for CI to say whether it works takes half an hour. Most of that time
is spent running tests that could not have been affected by the change. I built
Impacta to find out how much of the suite actually needs to run, and how often skipping
the rest would let a bug through.

This is what I built, how I measured it, and what the measurement changed.

## The idea

Impacta answers one question: given a diff, which tests can observe it?

It uses two sources. The first is a **per-test coverage map**. A small pytest plugin
switches coverage.py's *context* to the current test's node id before each test, so
every executed line is attributed to the test that ran it. A change inside a function
body selects exactly the tests that executed that body.

Coverage cannot answer everything. Code that runs at import time runs once for the
whole session, new files have no coverage yet, and a map built on an old commit has
stale line numbers. For those cases Impacta falls back to an **import graph** built
with `ast` and selects every test that imports the changed module, directly or not.

On top of both sits a set of rules for changes no analysis can trace: a changed lock
file or `pyproject.toml` runs everything, a changed `conftest.py` runs every test below
it. Every selected test carries the reason it was selected.

The [architecture page](architecture.md) has the details.

## Measuring it

A selection tool makes two promises: it runs fewer tests, and it does not miss
failures. The first is easy to show. The second needs failures to miss.

So the benchmark makes them. For each repository it samples real commits that touch
Python sources, builds the coverage map at the commit's parent, then injects small
mutations (flipped comparisons, changed constants, swapped operators) on the lines the
commit changed. Each mutant is run against the full suite first. Only mutants the full
suite detects count: a selection cannot be blamed for missing a bug no test catches.
Then each strategy picks its tests, and a mutant counts as caught if one of the picked
tests fails.

I compared four strategies:

- **Impacta**, coverage plus imports.
- **Imports only**, the fallback on its own.
- **Filename match**, the common heuristic: run `test_foo.py` when `foo.py` changes.
- **Random**, the same number of tests as Impacta, picked at random.

The random baseline matters most. Without it, a high catch rate could just mean the
selection is large.

## First results

Sixteen commits from click and humanize produced 35 mutants, 28 of which the full suite
detects. (A third repository, itsdangerous, was sampled too, but none of its commits
changed logic the suite could test.)

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) |
| --- | ---: | ---: | ---: |
| Impacta | 28/28 | 47.6% | 28.8% |
| Imports only | 28/28 | 100% | 100% |
| Filename match | 22/28 | 22.0% | 9.9% |
| Random, same size | 22/28 | 47.6% | 28.8% |

Impacta caught every detected bug while running under half of the suite on average and
under a third on a typical commit. Random selection of the same size missed six of
them, so the tests Impacta picks are the right ones, not just many. Filename matching
is cheap but missed six too, all on click, where it caught only 4 of 10.

The averages hide a skew. Some commits touch `pyproject.toml` or the package's
`__init__`, and those run the whole suite (about 7% of cases). Most commits run a
small fraction of it, which is why the median is so much lower than the mean.

## What the benchmark changed

### The import graph alone is useless on libraries

The imports-only strategy ran 100% of the tests on every commit. Both libraries
re-export their public API from the package's `__init__.py`, and every test imports the
package. In the import graph, every module reaches every test.

I had expected the graph to be a reasonable fallback. On application code with deep
module trees it is; on a library with a flat public API it degenerates to "run
everything". That made the coverage map the part that matters, and the graph a safety
net for what coverage cannot see.

### A changed signature does not mean "everything"

The first run of the benchmark showed some commits selecting far more than they
should. The cause: a `def` line runs when the module is imported, not when the function
is called, so the coverage map attributes it to import time. A changed signature
counted as an import-time change, went to the import graph, and through the re-exports
selected the whole suite.

But a signature change can only affect code that calls the function. Impacta now finds
each function's signature and body lines with `ast`, and maps a signature change to
the tests that ran the body: the tests that called the function when the map was
built are exactly the ones that ran its body.

### The map's commit is not the base

The other imprecision was about time. The map is built on some commit, and its line
numbers only make sense against that commit, so Impacta diffs the working tree against
the map's commit. But the user asks for changes since a *base*, which can be later than
the map. The first version selected tests for everything changed since the map was
built, including commits that were already tested.

The fix separates the two questions: the diff against the map's commit gives the line
numbers, and only files that also changed since the base are kept.

Neither imprecision made Impacta miss a bug; both made it run too much. That is the
direction I want errors to go, but a selection tool that runs too much loses its point.

## Widening the benchmark

The first round left the obvious objection open: two libraries with fast suites and
one-line bugs are the easy case. So I extended it in three ways:

- **More libraries:** marshmallow, more-itertools and flask.
- **Applications:** sqlite-utils and llm, two command line tools that keep their
  state in SQLite. llm also loads plugins through entry points, the kind of dynamic
  dependency an import graph cannot see.
- **Multi-line bugs:** besides single-line mutants, each commit gets one that
  combines several of them on different lines, and in different files when the
  commit touched more than one, like a change that is wrong in more than one place.

Before the new numbers, the wider benchmark found two more bugs in Impacta.

**Node ids with the wrong prefix.** sqlite-utils has no pytest configuration of its
own, and the benchmark checkouts lived inside Impacta's repository, which has one.
pytest walked up, took Impacta's directory as its rootdir, and every node id came
out as `bench/.work/sqlite-utils/repo/tests/...`. Impacta selects changed test files
by their path, `tests/...`, so they matched nothing and the first run reported misses
that were not real. The fix is one argument: Impacta now runs pytest with
`--rootdir` set to the project root. The same thing would have happened to anyone
whose project sits inside a directory with a pytest configuration.

**Flat layouts named wrong.** In more-itertools the import graph alone selected no
test at all for some changes, while the coverage map caught them. The quickstart
tells flat-layout projects to write `source-paths = ["mypackage"]`, and Impacta then
counted module names from inside the package: `recipes` instead of
`more_itertools.recipes`. Tests import the latter, so in the graph nothing depended on
the changed module. Coverage hid the bug, because it works on file paths. Module names
are now counted from the directory above the outermost package.

Both bugs made selection smaller, not larger: the direction that loses bugs. Both were
invisible in my own tests, which used one layout and one directory structure.

With them fixed, the run covered 56 commits from seven projects (itsdangerous again had
no usable commits), and 141 detected bugs:

| Strategy | Bugs caught | Tests run (mean) | Tests run (median) |
| --- | ---: | ---: | ---: |
| Impacta | 141/141 | 50.7% | 43.8% |
| Imports only | 141/141 | 91.3% | 100% |
| Filename match | 91/141 | 27.6% | 17.6% |
| Random, same size | 105/141 | 50.7% | 43.8% |

Impacta still missed nothing, including all 32 multi-line bugs. What changed is how
much it saves, and that depends on the project more than on anything else:

| Project | Kind | Detected bugs | Impacta tests run (mean) |
| --- | --- | ---: | ---: |
| llm | application | 12 | 19% |
| humanize | library | 29 | 38% |
| sqlite-utils | application | 32 | 46% |
| click | library | 24 | 50% |
| marshmallow | library | 16 | 63% |
| more-itertools | library | 27 | 76% |

llm saved the most, probably because its code and its tests are split by feature, so
a change reaches few of them. more-itertools saved the least: almost all of its code
sits in two large modules that every test imports. A third of its bugs were in code
that runs at import time, which goes to the import graph, and there the graph selects
nearly everything. It is also the one project where naming
conventions alone do well: `test_more.py` tests `more.py`, and filename matching
caught all 27 bugs with fewer tests. On click, the same heuristic caught 10 of 24.

## Against pytest-testmon

Beating baselines I wrote myself only goes so far. pytest-testmon is the mature
open-source tool for the same job, and it also builds on coverage.py, so I added it to
the benchmark, along with pytest-picked, which runs the test files a change touched.
Both run as their users run them, as pytest plugins in each project's environment;
testmon records its database at the commit's parent, the same point as Impacta's map.

Getting a fair measurement took three fixes to the benchmark itself:

- **Spaces in test ids.** Selections are read from `pytest --collect-only`, and my
  first parser split lines on spaces. Parametrized ids can contain spaces, even at the
  end (`test_echo_via_pager[test6-cat ]`), so testmon seemed to miss bugs it had in fact
  selected. Lines are now matched against the suite's own ids.
- **A filter testmon cannot use.** click's configuration runs pytest with
  `-m "not stress"`. testmon treats a run narrowed by `-m` as incomplete and selects
  every test the next time, so on click it would have looked like it never saved
  anything. The stress tests are now left out by path, for every strategy.
- **Stale bytecode.** Python reuses a cached `.pyc` when the source keeps its size and
  its modification time in whole seconds. A mutant like `a + b` to `a - b`, written
  within a second of the previous import, ran the old code and was recorded as
  surviving. The benchmark now clears the cache after every checkout and mutation.

The first two would have flattered Impacta. That is the point of checking them.

| Tool | Bugs caught | Tests run (mean) | Tests run (median) |
| --- | ---: | ---: | ---: |
| Impacta | 141/141 | 50.7% | 43.8% |
| pytest-testmon | 140/141 | 50.0% | 51.4% |
| pytest-picked | 122/141 | 24.3% | 13.3% |

Overall it is close to a tie on cost: testmon runs slightly fewer tests on average,
Impacta fewer on a typical change. Per project the difference is larger and goes both
ways. Impacta ran fewer tests on llm (19% against 44%) and sqlite-utils (46% against
55%); testmon ran fewer on click (35% against 50%) and more-itertools (66% against 76%). On
more-itertools a third of the bugs were in code that runs at import time: Impacta sends
those to the import graph, while testmon tracks each function on its own. testmon missed one bug, on click: the failing test sat
in a test file the same commit changed, and Impacta, which runs a changed test file
whole when its map does not know it, caught it.

pytest-picked is a useful reminder of how far a simple rule gets: running only the test
files the commit edited caught 86% of the bugs with a quarter of the suite, because most
commits change a test next to the code.

At that point the honest summary was that Impacta's selection was about as good as the
best existing open-source tool, not clearly better. So I looked at where its extra tests
came from.

## Following names instead of files

Almost all of them came from one place: code that runs at import time. A commit that
adds `reduce` to `from functools import partial`, defines a new constant, changes a
class attribute or adds a function next to its tests touches module-level code. Nothing
of that runs inside a test, so the coverage map has nothing to say, and Impacta handed
the file to the import graph. In a library that re-exports its API from `__init__.py`,
that meant every test.

But module-level code does something narrow: it binds names. Impacta now compares the
file before and after the change and works out which names it rebinds. An import counts
only for what it adds, removes or takes from elsewhere, so the `reduce` example rebinds
`reduce` and nothing else. An assignment rebinds its targets, a `def` or `class` its
name, a changed class attribute its class. Then it follows those names: through every
module that can see them (`from m import x`, `m.x`, re-exports in `__init__`), to the
functions that read them, whose tests the coverage map knows; and through the tests'
own helpers and fixtures, to the tests that use them. Module-level code that reads a
rebound name rebinds names of its own, followed the same way. When a change does
something names cannot describe, a function called for its effect or `os.environ` set at
import, the file still goes to the import graph, and the reason says so. The same
analysis narrows an edited test file to the tests the edit reaches, instead of the whole
file.

Two smaller rules helped: a `pyproject.toml` change runs the full suite only when tests
can see it (dependencies, the Python version, pytest settings, not a version bump), and
a source file that no test imported while the map was built selects nothing.

Making it safe found two more gaps, both hidden until then because whole files ran
anyway: unittest test classes not named `Test*` were not recognised as tests, and a
changed test helper (`tests/base.py`) did not select the tests that import it.

| Tool | Bugs caught | Tests run (mean) | Tests run (median) |
| --- | ---: | ---: | ---: |
| Impacta, before | 141/141 | 50.7% | 43.8% |
| Impacta, following names | 141/141 | 26.1% | 8.3% |
| pytest-testmon | 140/141 | 50.0% | 51.4% |
| Random, same size as Impacta | 73/141 | 26.1% | 8.3% |

Impacta now runs about half as many tests as testmon on average, and under a tenth of
the suite on a typical change, without missing a bug. The random baseline matters even
more at this size: the same number of tests picked at random misses half of the bugs.

The gain is uneven. On more-itertools, where most commits add a function next to its
tests, Impacta runs 1% of the suite; on marshmallow 56%, because its test helpers build
schemas from most of the library, so a change to a field class reaches most tests by
name. That is the cost of staying safe: following names is only as narrow as the code
that reads them.

What Impacta adds besides the selection is around it: a comparison with a git ref for
pull requests, a reason for every test, rules for dependency and data files, a CI
integration that checks its own misses, and an MCP server for agents.

## What running it on itself found

Impacta's own CI runs through Impacta: pull requests run the affected tests, pushes to
`main` run everything and check what selection would have skipped. Running on itself
and on a matrix of Python versions and operating systems found three more problems:

- **A flaky test in the sharding logic.** A test simulated several CI shards in one
  process, and each shard updated the coverage map, so later shards saw different
  durations and computed a different split. Real shards each start from the same cached
  map; the test now does too.
- **Python 3.14.** Fifteen tests failed. Python 3.14 makes coverage.py use
  `sys.monitoring`, which reports each line only the first time it runs, for
  performance. With per-test contexts, only the first test to run a line got credit
  for it. Every other test looked like it did not depend on that line. That would
  have been a silent, serious false negative; Impacta now forces the C tracer for
  per-test coverage.
- **Windows.** Diffs were decoded as strict UTF-8, so one file in another encoding made
  the whole diff unreadable, and failure locations sent to agents used backslashes.

The Python 3.14 bug is the one I think about most. Every test passed on 3.13. The
benchmark would not have caught it either, because it ran on 3.13. Only running the
same suite on the new version showed it.

## Limits

The sample is still small: seven projects, 56 commits, mutants of up to three lines.
Both applications run their whole suite in minutes against a local SQLite file. Web
applications backed by a database server, network calls, subprocesses and data loaded
through computed paths have dependencies no coverage map sees. I tried two larger
web applications, whose suites took between five and fifteen minutes on the two-core
machine the benchmark ran on; ten commits each would have taken most of a day. They
are the next thing to measure, on better hardware. The [limits page](limitations.md) lists those cases and what to do
about each.

The honest answer to "is it safe to skip tests?" is that it depends on the codebase,
and the only way to know is to measure on yours. That is why the CI integration checks,
on every full run, whether selection would have missed a failure. Over time that check
is a better benchmark than mine.

## What I would do next

- Run the benchmark on web applications with a database server and long suites.
- Follow names reached through strings (`getattr(module, "name")`, registries keyed
  by name), the main way name following could miss a dependency.
- Track dependencies through subprocesses by enabling coverage in child processes.
- Use the selection check's history to decide when a repository has earned
  selection on pull requests, instead of turning it on by default.

The code, the benchmark and the raw results are on
[GitHub](https://github.com/AnaseDouramane/Impacta).
