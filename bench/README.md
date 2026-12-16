# Benchmark

The benchmark answers two questions about Impacta on real code:

1. **How many tests does it skip?** The share of the suite it selects per change.
2. **What does skipping cost?** How many real bugs the selected tests would miss.

The second number is the one test selection tools rarely publish. Merged commits
almost always pass their tests, so replaying history alone says nothing about
missed failures. The benchmark therefore injects bugs.

## Method

For each repository in [`manifest.toml`](manifest.toml), pinned to an exact commit:

1. **Sample commits.** Non-merge commits behind the pinned ref that modify at most
   six existing Python source files, spread evenly over the last 400 commits.
2. **Record the coverage map at the parent commit**, the way a developer would have
   it before making the change: the full suite runs once with per-test coverage.
3. **Inject bugs into the lines the commit changed.** Each single-line mutant
   changes one expression on one line: an inverted comparison, an operator swap,
   an off-by-one constant, `and`/`or` swapped, a dropped `not`, or `return None`.
   Up to three per commit, chosen reproducibly and spread over different lines
   and kinds of change. With `--multi`, each commit also gets multi-line mutants:
   several single-line mutants applied together on different lines, in different
   files when the commit touched more than one, like a change that is wrong in
   more than one place. Commits whose changes contain nothing to mutate (version
   bumps, messages, annotations) are skipped.
4. **Ground truth.** With the commit and the mutant applied, the full suite runs.
   Tests that already fail without the mutant are ignored. The mutant is
   *detected* if any other test fails; those tests are its *killers*.
5. **Selection.** Each strategy picks tests for the change from the parent to the
   mutated working tree. A strategy *catches* the mutant if it selects at least one
   killer. Only detected mutants count: no selection can be blamed for a bug the
   whole suite misses.

### Strategies compared

| Strategy | What it runs |
| --- | --- |
| Impacta | Line-level selection from the coverage map, with the import graph for what the map cannot answer |
| Impacta, imports only | File-level selection from the import graph alone (no coverage map) |
| [pytest-testmon](https://github.com/tarpas/pytest-testmon) 2.4.2 | Tests whose recorded code changed, from its own database built at the parent commit like Impacta's map |
| [pytest-picked](https://github.com/anapaulagomes/pytest-picked) 0.5.1 | Test files changed since the parent commit (`--mode=branch`) |
| Filename match | Test files whose name contains a changed module's name, e.g. `test_core.py` for `core.py` |
| Random | As many tests as Impacta selected, picked at random |
| Run everything | The full suite |

The random baseline checks that Impacta is safe because it picks the *right*
tests, not just many of them.

The other tools run as their users run them, as pytest plugins in the repository's
environment, and their choice is read from `pytest --collect-only`: testmon with
`--testmon-nocollect`, so every mutant of a commit is compared with the same parent.
Every other pytest run disables them (`-p no:testmon -p no:picked`), so the ground
truth does not depend on them. testmon treats a run narrowed with `-m` or `-k` as
incomplete and selects every test the next time; click's own configuration narrows
its suite that way, so its stress tests are left out by path instead, for every
strategy.

### Metrics

- **Bugs caught**: detected mutants whose killers were selected, over all detected mutants.
- **Tests run**: selected tests over all tests, averaged per mutant (mean and median).
- **Test time**: summed durations of the selected tests over the whole suite's, averaged per mutant.
- **Full suite**: how often the strategy fell back to running everything.

- **Time to first failure**: testing time until a failing test has run, in the order the
  strategy runs its tests, over the whole suite's time; the median over caught bugs.
- **Intervals**: a 95% Wilson interval for the miss rate, and a 95% bootstrap interval for
  the mean share of tests run that resamples whole commits.

A test that passed before the change and no longer runs, because its file stopped
importing, counts as failing: running it would show the error.

### Real fixes, undone

With `--fixes N`, up to N commits per repository whose subject says they fix
something (*fix*, *bug*, *regression*, *crash*, *broken*, *incorrect*, *wrong*) and
that change both source files and tests are replayed backwards: the map is recorded
at the fix, the fixed source files are put back as they were before it, and the
fix's tests stay. The tests that then fail are the ground truth. Mutants are bugs the
benchmark invents; these are bugs someone wrote, with a test written for them.

### Held-out repositories

Repositories marked `held-out = true` in the manifest were never used to improve
Impacta. `run` leaves them out unless asked with `--set held-out`, and they are run
with Impacta's code frozen, into their own results directory. The summary records
the commit of Impacta that produced it. See [the validation page](../docs/validation.md).

### Replay and chain

Two more modes check Impacta as it changes and as it is used day to day:

- **`replay`** scores the current code on the changes an earlier run already
  measured, reusing their ground truth: it rebuilds each map, applies the change,
  selects, and compares with what the code of that run selected. A change to
  Impacta can be checked against hundreds of known bugs in minutes, without running
  any suite again.
- **`chain`** follows a project's last commits the way a developer works: the map is
  recorded once, then at each commit the selected tests run and update it, and it is
  never rebuilt. After each commit that changed source code, a few bugs are put on its
  changed lines and checked against the full suite, for Impacta and for testmon, which
  follows the same history. At the end, a map recorded from scratch is compared with
  the one updated all along, line by line.

- **`compare`** scores pytest-impacted and pytest-incremental on the changes earlier
  held-out rounds measured, next to the testmon and picked selections those rounds
  recorded, with Impacta's current code.

### Why a selection misses

`analyze` rebuilds the parent's coverage map for each miss and puts it in one of
these categories:

- **unknown test**: the killing test did not exist, or had another id, at the parent commit.
- **file not run**: the killing test never ran the mutated file at the parent commit;
  it reaches the new code through a path the commit added.
- **lines not run**: the killing test ran the file, but none of the changed lines;
  the commit added a branch that only this test exercises.
- **graph gap**: the change fell back to the import graph, and the killing test does not
  import the changed module (dynamic import, plugin or fixture).

## Limits

- Mutants are a proxy for real bugs. They are small, single-line and syntactically
  valid, which matches many agent mistakes but not design errors. Undone fixes are
  real bugs, but only those a later commit fixed together with a test, and the
  subject filter takes some commits that fix typos or tests rather than bugs; when
  undoing one makes no test fail, it counts as undetected.
- Durations come from one machine and include noise; ratios are more stable than seconds.
- Old commits are tested with today's versions of pytest and other test dependencies.
  Commits whose suite no longer runs are skipped and listed in the results.
- Eight development repositories (six libraries, two applications that keep their
  state in SQLite) and seven held-out ones (four libraries, three command line
  applications). Web applications backed by a database server,
  network calls and suites that take many minutes are not covered: on the machine
  the results come from, a suite of ten minutes made the run impractical.
- Each repository is labelled `library` or `application` in the manifest; the
  report breaks results down by that label and by single-line and multi-line
  mutants. Groups are small, so differences between them are indicative only.

## Reproduce

Requires [uv](https://docs.astral.sh/uv/) and network access to GitHub and PyPI.

```bash
uv run python bench/run_benchmark.py run --commits 10 --mutants 3 --multi 1 --jobs 2
uv run python bench/run_benchmark.py analyze
uv run python bench/run_benchmark.py report
```

The published results use five commits for llm, whose suite takes about three
minutes (`--repo llm --commits 5`), and ten for every other repository.

Repositories and virtual environments are created under `~/.cache/impacta-bench/`
(`--work-dir` to change it), outside this repository so its pytest settings do not apply. Results go
to `bench/results/`: one JSON line per mutant in `<repo>.jsonl`, the aggregate in
`summary.json`, and the readable report in [`REPORT.md`](results/REPORT.md).
An interrupted `run` resumes where it stopped.

The held-out validation, with Impacta's code frozen first:

```bash
uv run python bench/run_benchmark.py --results-dir bench/results-heldout run \
    --set held-out --commits 8 --mutants 3 --multi 1 --fixes 8 --jobs 4
uv run python bench/run_benchmark.py --results-dir bench/results-heldout report
```

Replay and chain, as in the [third round](../docs/validation.md#third-round-the-map-that-keeps-itself-up-to-date):

```bash
uv run python bench/run_benchmark.py replay bench/results-heldout-2 --out bench/results-replay-2
uv run python bench/run_benchmark.py --results-dir bench/results-chain chain \
    --set held-out --steps 20 --mutants 2 --seed 1
```

Every tool on the held-out changes, as in the [fourth round](../docs/validation.md#fourth-round-against-the-most-used-plugins):

```bash
uv run python bench/run_benchmark.py compare source=bench/results-heldout-2 \
    tests=bench/results-heldout-tests-2 stale=bench/results-heldout-stale-2 \
    --out bench/results-compare
uv run python bench/run_benchmark.py --results-dir bench/results-chain-5 chain \
    --set held-out --steps 20 --mutants 2 --seed 1
```

To add a repository, append an entry to `manifest.toml` with its URL, a full commit
sha, its source and test paths, the packages its tests need, its `kind`, and a
`timeout` in seconds for one run of its suite if it needs more than 900.
