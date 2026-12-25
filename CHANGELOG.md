# Changelog

All notable changes to Impacta are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). Before 1.0, a minor
version can change behaviour or configuration.

## [Unreleased]

## [0.1.0] - 2026-12-25

First release meant for use on real projects.

- `pytest --impacta` runs only the tests your changes can affect. The first run records
  which lines each test executes; every run after keeps that map up to date. There is
  nothing to configure, and git is optional.
- It works with `pytest-xdist`, `-k`, `-x` and `--lf`, and on Python 3.12 and later with
  `pytest-cov`.
- `impacta watch` for every save, a GitHub Action for pull requests, and an MCP server for
  coding agents.
- What it can miss is written down in the
  [known limits](https://github.com/AnaseDouramane/Impacta/blob/main/docs/limitations.md).

The details below compare it with the earlier development versions.

### Added

- `pytest-cov` and `coverage run` can measure the same run (Python 3.12 and later): the map
  is recorded beside them, in the programs a test starts too, and their report is the one
  they give alone. A project with `--cov` in its `addopts` never got a map before, and ran
  every test each time. When only some tests run, `--cov-fail-under` is left for full runs,
  and with nothing to run no report is made.
- Code a test runs in a child process (`subprocess`, `multiprocessing` with spawn
  or forkserver, a server started by a fixture) is measured and attributed to that
  test. So is what a forked child runs, on Python 3.12 and later: each line is kept
  as it runs, so a pool may stop its workers at any moment. On Python 3.11 a test that
  forks counts as running every line of the project modules it had loaded.
- `impacta check-order TEST` finds the test another one depends on (state left
  behind) by halving the tests before it; selecting either then runs both. A run
  points out failures that nothing in the change explains.
- Monorepos: a package tracks its sibling packages installed in editable mode, and
  git paths are rooted on the package, so `--base` and CI mode work in a
  subdirectory of the repository.
- Benchmark: Django REST framework, FastAPI and LangChain core (`--set frameworks`).
- `pytest --impacta` needs no setup: the first run records the coverage map, and
  every later run selects from it and updates it, in the same process. It works
  with `-k`, `-m`, paths, `-x`, `--lf` and pytest-xdist, runs failing tests first,
  and exits with 0 when nothing is affected. `--impacta-all` runs every test and
  rebuilds the map.
- `impacta watch` reruns the affected tests whenever a file changes.
- The map records the interpreter and installed packages its tests ran with; when
  they change, the next run runs the full suite (`check-environment = false` turns
  it off). `--impacta-env NAME` / `IMPACTA_ENV` keep a separate map per environment.
- Benchmark: `replay` scores the current code on changes an earlier run measured,
  `chain` follows real history with a map that is updated by every run and never
  rebuilt, and `compare` scores pytest-impacted and pytest-incremental too, next to
  pytest-testmon and pytest-picked.
- A run says when selected tests no longer exist ("3 selected test(s) no longer
  exist"): renamed or deleted, or made to disappear by a change.
- Python code outside `src/` (`tools/`, `scripts/`) is measured without a setting.
- `impacta select --python` compares the packages of the environment the tests run in.
- GitHub Action: affected tests on pull requests, full suite with a selection check
  on pushes, merge queues and schedules, coverage map cached per commit, sharding,
  pull request comments and job summaries (`impacta ci run`).
- `impacta stats`: test time saved so far.
- Python 3.14 support; tests on macOS and Windows.
- Releases published to PyPI from tags with trusted publishing.
- Documentation site: quickstart, CI and MCP guides, architecture, comparison with
  other tools, and known limits.
- `examples/`: GitHub Actions workflows, a pre-push hook and a sample configuration.

### Changed

- Recording the map costs less than half as much on Python 3.12 and later. Impacta
  watches the project's functions itself through `sys.monitoring`, instead of having
  coverage.py look again at every library function in each test and write to its
  database at each switch. The same lines are recorded for the same tests. Whole
  suites with recording: click 9.5 s to 6.0 s (3.9 s without; pytest-testmon 9.0 s),
  Django REST framework 9.4 s to 6.4 s (4.7 s without; pytest-testmon 8.6 s).
- Faster selection on big changes: following import-time changes through the
  modules reads each module once (rich's typing update: 133 s to 9 s), and the
  map's coverage of a file is read once per selection.
- The first selection after a recording is faster: what it needs to know of each file is
  worked out while pytest runs the suite (LangChain core: 0.9 seconds instead of 4.9).
- Fewer tests selected on the changes that selected the most:
  - a type named only in annotations (`def complete(self) -> list[Item]`) no longer
    counts as changing the function, its class and all that uses it, unless something
    may read the annotations (click: 75 entries instead of 448);
  - a new release number selects the tests that read it, look into it or say the old
    one, not every test that ran a line passing it on (LangChain core: 19 tests
    instead of 384);
  - a data file some test was seen reading is known by who reads it: the tests that
    only name its folder are left out (LangChain core's generated documentation: 3
    tests instead of 2,782);
  - `pyproject.toml` read by an installed plugin counts for its `[tool]` tables only,
    and folders the blockbuster package looks through while it patches the standard
    library are not taken for what the test reads (FastAPI: 8 tests instead of 5,222);
  - the settings read while the cases of a parametrized test are collected count for
    the case named after them (pylint: 77 entries instead of 1,221);
  - a change under `if __name__ == "__main__":` selects the tests that run the script,
    not those that import the module (rich: 8 tests instead of 955);
  - `pyproject.toml` settings that only shape the source archive (`[tool.flit.sdist]`)
    and a `setup.py` that only calls `setup()`, added or deleted, no longer run the
    full suite (click, more-itertools, yamllint);
  - a value kept for later tests is given to those that read it by its name, not to
    all that run a `getattr`, unless some code says that name in a string, and new
    content of a file is not taken to change what `is_file()` or a listing said
    (Sphinx: 213 entries instead of 1,217);
  - what a forked child ran is known line by line, on Python 3.12 and later, instead
    of counting as every line of what was loaded (pylint: a change to one checker runs
    18 tests instead of 146);
  - a value set in the body of a class goes to the tests that read it by its name, as a
    method does, not to all that use the class, and a file named in one (a template) goes
    to them too (Django REST framework: 246 tests instead of 929);
  - a parameter added on a line of its own is a change for those who call the function,
    not a new class or function for all that name it (sqlite-utils: 634 tests instead of
    1,208);
  - a method that hands over to its base class by name (`Cache.clear(self)`) is not taken
    to fill a value that tests share (cachetools: 128 tests instead of 331);
  - a comment changed at the end of a line of code selects nothing, as one on a line of its
    own (humanize: no test instead of 302), nor does an import added under
    `if TYPE_CHECKING:` (humanize: 11 tests instead of 156), or the docstring of a
    function that changes a global (humanize: no test instead of 617).
- More precise selection, as safe:
  - a changed constant (a version string) selects the tests that ran a line
    reading it, not every test that ran the function holding that line;
  - a line added at the top of a function body selects the tests that ran the
    body, not those that only defined the function (FastAPI's request handler:
    3,993 tests instead of 5,082);
  - a signature change that runs nothing new when the function is defined
    (a new literal default) selects the tests that call the function, not those
    that only imported its module (pytest: 223 tests instead of 451);
  - a test file that names a folder on the way to another file
    (`join(HERE, "functional", "a", "arguments.py")`) no longer counts as
    reading every file in that folder (pylint: 68 tests instead of 199);
  - tox.ini counts only for its `[pytest]` section, setup.cfg and setup.py not
    for package metadata, and `noxfile.py` no longer runs the full suite;
  - a changed docstring selects the doctests of its file, not every test that
    imported the module or ran the function;
  - the import-time tracer keeps an outline of each file on disk (what it
    imports, reads and defines as fixtures, by content), and parses only the
    files that may read a changed name;
  - selection is about twice as fast: each folder walked and each file parsed
    once per selection, one system call per file, the import graph built only
    when a module changed, and the import-time tracer working out each
    module's uses once (median step: rich 76 to about 40 ms, langchain-core
    178 to about 90 ms); once the package directories change with the same
    packages, the new key is kept so the next selections need not read them;
  - a data file added for a test parametrized over data files runs the new
    case named after it, found at collection, instead of every case (pylint's
    new `bad_dunder_name_py39`: 161 tests instead of 1,210); with no case of
    that name, the whole function runs as before;
  - a selection keeps the outlines it does not need for the next twenty, and only
    writes the new ones.
- The map records its commit with one `git status` after every run.

- On Python 3.12 and later, tests are measured with `sys.monitoring`, which
  reports each line once per test instead of every time it runs: a recording run
  of rich takes 6.0 s instead of 7.0 s (4.5 s without measuring), with the same
  map. `IMPACTA_COVERAGE_CORE=ctrace` keeps coverage.py's C tracer.

- Changes are found by comparing the files on disk with the copy of the project the
  map keeps, so git is optional, uncommitted work counts, and the map stays usable
  on any branch or after a rebase. `--base` still narrows the changes to those since
  a git ref. The default for `select`, `run` and the MCP tools is every change since
  the map was last updated.
- Runs keep the map exact instead of marking changed files stale: tests that did not
  run are renumbered through the diff. Tests a change affected that did not run (left
  out with `-k`, never reached after `-x`, dropped by a budget, failing, or in a file
  that could not be imported) stay selected until they run and pass.
- Changed lines come from git's diff algorithm (`git diff --no-index`), and renamed
  files are followed.
- Without a `src` or `tests` directory, the project root is used, so flat layouts
  need no configuration.

- Code that runs at import time (imports, constants, class attributes, decorators)
  is followed by the names a change rebinds, to the functions and tests that read
  them, instead of selecting every test that imports the module. On the benchmark
  the mean share of tests run fell from 51% to 26%, the median from 44% to 8%.
- An edit to a test file outside any test selects only the tests it reaches.
- A `pyproject.toml` change runs the full suite only when tests can see it
  (dependencies, Python version, entry points, build, pytest settings).
- A source file no test imported while the map was built selects nothing; maps
  record whether they come from a run of the whole suite.
- What depends on the language sits behind one interface, `impacta.languages`, with
  Python as its first implementation, chosen by a new `language` setting. Selection
  is unchanged.

- The coverage map measures test code too: helpers, fixtures and `conftest.py`.
  A change there selects the tests that ran it, instead of a whole file or
  directory, and the setup of a session or module fixture, which runs once,
  counts for every test that uses it.
- Tests added after the map was recorded are selected: the map knows nothing of
  what they run.
- A test the change deleted is never asked for, so the run does not fail on it.

### Security

- The interpreter named in a map is never run to compare packages: a map restored
  from a cache could name any program. Its packages are read from their folders.
- A project's settings can no longer send your API key and your changes to a server
  of their choice: an address other than the provider's needs
  `IMPACTA_LLM_BASE_URL` in your own environment, and `api-key-env` must name an
  API key.
- The map keeps the hash, not the text, of files that hold secrets by their name
  (`.env`, private keys, `credentials.json`) and of files git ignores. The optional
  model never sees them, nor values that look like passwords or tokens in the others.
  The map file is readable by its owner only.
- Text from tests and file names can no longer break out of its block in the pull
  request comment, or mention people.
- The actions that the tests, the builds and the GitHub Action use are pinned to a
  commit, and releases are built without a cache.
- A base starting with a dash is refused. git read it as an option, so
  `--base=--output=FILE` overwrote FILE, from the command line, the GitHub Action
  and the MCP tools, `select_tests` included.
- The GitHub Action passes its inputs to the shell as variables instead of pasting
  them into the script, where a branch name used as `base` could run a command.
  Variables and wildcards in `pytest-args` are no longer expanded.

### Fixed

- `impacta run` and `impacta map build` stopped with an internal error on Python 3.11 in a
  project with `--cov` in its `addopts`; they leave `pytest-cov` out now.
- `--no-cov` was not taken into account: the map was not updated.
- `.coverage` no longer counts as a changed file in a project without git.
- A test that takes `sys._getframe` away for a while, as attrs' suite does, no longer
  ends the recording run.
- Code added inside a function could select no test at all: beside a blank line, a
  comment or the end of a branch no test took, the lines next to it said nothing about
  who gets there. The statement that follows in the same block now does, or the one
  before, or the header of the block. The same goes for a new `else:`, `except` or
  `case`, for a `global` that goes, and with `--base` for a line taken out before the map
  was recorded. In random edits of random functions, one run in ten that changed was
  missed; now none in 37,000.
- Tests a change could break were not selected when the change reached them through:
  - a value another test had made: `lru_cache`, `cached_property`, a global or an
    attribute filled on first use (of an object other tests share, even when a test
    makes one of its own), what a `__getattr__` works out once and sets on the object
    (Django REST framework's `api_settings`), a singleton;
  - a registration: `@register(...)`, a new subclass, a metaclass or
    `__init_subclass__` filling a table that other tests read;
  - a file read, listed or looked for by a Python process the test starts, one that
    appears where a test looked for it, or one git ignores;
  - the teardown of a module or session fixture, a fixture asked for with
    `request.getfixturevalue`, or a hook of a `conftest.py`;
  - source code read as text (`inspect.getsource`), and the signature copied by
    `mock.patch(..., autospec=True)`;
  - an import that no longer works: one test that loads the file always runs.
- Following values from test to test stays precise and quick on large projects: only the
  tests that made a value are searched, once for all values, and a value that many tests
  make counts only when most of them ran the change (SQLAlchemy, 29,106 tests: `Session.delete`
  selects 278 tests in a few seconds, not all of them after more than seven minutes).
- With Hypothesis installed, any change to a module selected every test: its pytest
  plugin reads the code of all imported modules, which counted as the tests reading it.
- A method added to a class or removed from it selects the tests that ran it and those
  that reach code asking for it by name, no longer everything that uses the class (Django
  REST framework's new `BooleanField.iter_options`: 47 test functions instead of 286).
  The whole class still counts when other code may call the method: Python (`__eq__`), a
  library the class extends, a decorator, a base class that needs it to make an object, or
  code run on import that goes through all a class has (a metaclass, `dir(cls)`).
- An import under `if TYPE_CHECKING:` that changes no longer counts as a change: no
  running code reads it.
- Python's warnings about the code read (`invalid escape sequence`) are not printed
  during a selection.
- The map of a project installed with setuptools (`pip install -e .`) was never recorded:
  its `egg-info` was taken for an installed copy.
- On Python 3.11 and 3.12 a test could wait for ever when async code imported a module
  under a tool that forbids blocking calls in the event loop.
- Without a usable map, `impacta run` could run only the tests the import graph finds,
  and pass while others failed. It runs the whole suite now; in CI, parallel shards
  split it.
- A run that did not complete, or a full run that found no test, was reported as
  passed in the pull request comment and to agents.
- A deleted line starting with `-- ` (an SQL comment) was read as a file header in
  the diff, and names with special characters were decoded wrongly.
- The time and last outcome of a test were mixed with those of tests whose name begins
  alike, which changed budgets, order and shards.
- A test deleted from a class, or whose name begins the name of another test, was still
  asked for after it was gone.
- An unknown setting, a bad `--base`, or a file called `.impacta` is reported in one line,
  by pytest and the MCP tools too, instead of a traceback. The MCP server reads the
  settings again when they change.
- The map cached by the GitHub Action is kept per Python version.
- A change to `conftest.py` no longer selects test files in folders pytest skips
  (`norecursedirs`), which could stop the whole run.
- A base that is not a ref but names a file or folder is an error. git took it for
  a path, and tests were selected from the wrong comparison.
- `impacta ci run` reports a base git does not know as an error, not a traceback.
- A project installed without `-e` (`pip install .`) had its changes select nothing:
  its tests import the copy in `site-packages`, which was not measured, so a pull
  request that broke a test could pass. The copy is measured now, and what runs in it
  counts for the source file. An installed copy that is out of date is reported, and
  one that cannot be compared or measured runs the full suite. Maps recorded before
  this are rebuilt by the next run.
- A change to library code that runs while a test file is imported could leave out
  tests it breaks: `@app.get("/items")` at module level runs the routing code once,
  before any test. Those lines now count for every test of the file, and for every
  test that uses the module that ran them (`tests/main.py`, an example application),
  whoever imported it first. Maps recorded before this are rebuilt by the next run.
- An object made while a file is imported (`CODECS = [Codec("utf-8")]`, in a module or in
  the test file itself) did not carry a change to the constructor or the methods that made
  it, and what a function made on import did not carry a change to its default values: the
  tests that use them were left out.
- A change to a function the library calls only through another one while it is
  imported (`HOME = clean("/home")`, where `clean` calls the changed function)
  selected no test.
- A test run killed half way with exit code 1 (pytest-timeout ends the process so)
  was recorded as a complete map, and the tests it never reached were not selected
  afterwards. It is an error now, and the map is left as it was.
- Benchmark: a test the suite never reached, because the change made the session
  stop early, no longer counts as failing. `replay` counts once a test that is selected
  both by its function and by one of its cases.
- The package check read Impacta's own environment, not the tests', when both
  are virtual environments linked to the same Python: an upgraded package in
  the project's environment did not run the whole suite.
- Tests the import-time tracer finds by name are left out when their file is
  one the suite does not collect (`--ignore`, `norecursedirs`): click's stress
  tests, kept out with `--ignore`, ran for hours.
- A setup.py that reads its README in a `with` block, then with
  `Path.read_text`, changed only metadata: it no longer runs every test
  (cookiecutter). A deleted tox.ini counts only for its `[pytest]` section.
- `if sys.platform != "win32" and __name__ == "__main__":` is a main guard too:
  its body never runs on import (rich's change to `console.py` ran all 977
  tests, now 442). The `else` branch of a main guard does run on import, and
  now counts.
- Found replaying the last commits of 21 projects:
  - a function called by module-level code at import time (humanize's
    translation markers, Jinja's `optimizeconst` decorator): a change to its body
    now reaches what that code built; a change to a module's `__getattr__` runs
    every test that imports the module;
  - a changed default value in a signature, in a module loaded before measuring
    began (pytest's own code, pytest plugins), selects the tests that call it;
  - test files pytest never collects are never selected: in folders matched by
    `norecursedirs` (new setting `skip-dirs`), outside the test paths (another
    package of a monorepo), or kept out by the project's configuration;
  - with pytest-testmon in the same run, the plugin no longer stops on the
    stand-ins testmon reports for the tests it skips;
  - settings of tox, ty, typos and other tools in `pyproject.toml` no longer run
    the full suite.
  - test files are recognised by pytest's `python_files` (new setting
    `test-files`): pytest's own `testing/python/*.py` were taken for helpers, so
    tests added there were not run;
  - a signature change that keeps the function's name and decorators runs the
    tests that call it, and no longer everything that reads its class (pytest's
    `xfail` selected 4,877 tests instead of 7);
  - Poetry's package metadata (`[tool.poetry]` version, homepage) and added pytest
    markers no longer run the full suite.
- Large suites, found on pytest, Sphinx, SQLAlchemy and pylint:
  - the map stores each distinct set of lines once: 105 MB instead of 1.15 GB for
    SQLAlchemy's 29,000 tests, and reading their coverage takes 133 MB of memory
    instead of running out of it;
  - an edit to comments or blank lines in a Python file selects nothing (appending a
    comment to a module selected 15,000 SQLAlchemy tests);
  - tests a plugin replaces while collecting (SQLAlchemy makes one class per
    database) are no longer owed a run forever, and settling owed tests takes linear
    time instead of longer than the suite;
  - without settings, pytest's `testpaths` and a top-level `test` folder are the test
    paths, so pytest's documentation examples are not owed a run;
  - a test that forks (multiprocessing) no longer writes into the run's coverage data;
  - `impacta select` no longer crashes on test ids with brackets such as `[/a/]`.
- A test method inherited from a mixin, or from a test class with subclasses, is
  selected in every class pytest runs it in; the mixin's own id named nothing.
- `impacta run` asked pytest for tests by id, so a test deleted since the map was
  recorded failed the whole run; it now selects nothing.
- With pytest-xdist, a test's wider fixtures could be lost when the main process and
  the worker both reported it.

- Edits to test files could miss tests. Lines deleted outside the tests (from a
  fixture or a helper) were not looked at, so a deletion alone selected nothing; a
  helper method of a test class selected no test; and with a map older than the
  base, deleted lines were read in the wrong version of the file.
- Test helpers imported relatively (`from . import Mixin`), tests defined under an
  `if` or `try`, and Python files that tests use as data (found through the
  directory the tests name) were missed.
- Turning an autouse fixture off selected none of the tests it used to run.
- A change in a test class outside its tests runs the class as a whole, with the
  tests it inherits.
- A changed test helper (`tests/base.py`) selects the tests that import it.
- unittest test classes are recognised whatever their name.
- Projects without their own pytest configuration, inside a directory that has one:
  test ids no longer get that directory's prefix, so changed test files are selected.
- `source-paths = ["mypackage"]` in a flat layout: modules are named
  `mypackage.module`, so the import graph finds the tests that depend on them.
- On Python 3.14, coverage's default core recorded each line only for the first test
  that ran it; per-test coverage now uses the C tracer.
- A file in an encoding other than UTF-8 no longer breaks reading the diff.
- Failure locations use forward slashes on Windows too.

### Benchmark

- Seven projects, including two applications that keep their state in SQLite, and
  mutants that change two or three lines at once; results broken down by kind of
  project and size of change.
- pytest-testmon and pytest-picked measured on the same commits and bugs.
- Held-out validation on seven more projects, run once with the code frozen: real
  bug fixes undone as well as injected bugs, confidence intervals, and the time to
  the first failing test.
- A change that broke a test file's import was counted as undetected, and made
  the other tools look as if they selected nothing; both are fixed.

## [0.0.7] - 2026-12-01

### Added

- MCP server (`impacta mcp`, extra `impacta[mcp]`) with `select_tests`,
  `run_impacted_tests`, `explain_selection` and `map_status`, compact failure reports,
  timeouts and cancellation, and the last run as a resource.

## [0.0.6] - 2026-12-01

### Added

- Non-Python changes: classification, tracing by file name, and an optional model
  layer (extra `impacta[llm]`) that can only add tests, with caching and cost tracking.

## [0.0.5] - 2026-11-29

### Added

- Benchmark on real commit histories with injected bugs, baselines and miss analysis.
- Function signature changes select the tests that call the function.
- Edits inside a test file select only the edited tests.

## [0.0.4] - 2026-11-29

### Added

- Selection engine combining coverage and the import graph, full-suite rules,
  `always-run` and `ignore`, ordering by failures and duration, flaky test detection,
  time budgets, `impacta select`, `impacta run` and `pytest --impacta`.

## [0.0.3] - 2026-11-29

### Added

- Per-test coverage map in SQLite (`impacta map build`, `impacta map status`),
  incremental updates and pytest-xdist support.

## [0.0.2] - 2026-11-28

### Added

- Import graph and file-level test selection (`impacta graph`).

## [0.0.1] - 2026-11-26

### Added

- Project skeleton, CLI and configuration in `pyproject.toml`.

[Unreleased]: https://github.com/AnaseDouramane/Impacta/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/AnaseDouramane/Impacta/compare/v0.0.7...v0.1.0
[0.0.7]: https://github.com/AnaseDouramane/Impacta/compare/v0.0.6...v0.0.7
[0.0.6]: https://github.com/AnaseDouramane/Impacta/compare/v0.0.5...v0.0.6
[0.0.5]: https://github.com/AnaseDouramane/Impacta/compare/v0.0.4...v0.0.5
[0.0.4]: https://github.com/AnaseDouramane/Impacta/compare/v0.0.3...v0.0.4
[0.0.3]: https://github.com/AnaseDouramane/Impacta/compare/v0.0.2...v0.0.3
[0.0.2]: https://github.com/AnaseDouramane/Impacta/compare/v0.0.1...v0.0.2
[0.0.1]: https://github.com/AnaseDouramane/Impacta/releases/tag/v0.0.1
