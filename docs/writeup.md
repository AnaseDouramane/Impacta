# Running half the tests and missing nothing: what a benchmark taught me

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

## Results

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

The sample is small: two libraries, sixteen commits, single-line mutants. Pure-Python
libraries with fast suites are the easy case. Applications with databases, network
calls, subprocesses and data loaded through computed paths have dependencies no
coverage map sees. The [limits page](limitations.md) lists those cases and what to do
about each.

The honest answer to "is it safe to skip tests?" is that it depends on the codebase,
and the only way to know is to measure on yours. That is why the CI integration checks,
on every full run, whether selection would have missed a failure. Over time that check
is a better benchmark than mine.

## What I would do next

- Run the benchmark on applications, not just libraries, and with multi-line mutants.
- Track dependencies through subprocesses by enabling coverage in child processes.
- Use the selection check's history to decide when a repository has earned
  selection on pull requests, instead of turning it on by default.

The code, the benchmark and the raw results are on
[GitHub](https://github.com/AnaseDouramane/Impacta).
