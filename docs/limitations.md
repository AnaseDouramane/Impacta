# Limits and known false negatives

A test selection tool is only as useful as it is honest about what it misses. A
*false negative* is a test that would fail but is not selected. These are the cases
known to cause one, what Impacta does about each, and what you can do.

## Known false negatives

| Case | Example | What Impacta does | What you can do |
| --- | --- | --- | --- |
| Dynamic imports | `importlib.import_module(f"plugins.{name}")` | Not in the import graph; caught by coverage only if a test ran that path when the map was built. Renaming or deleting such a module runs the full suite | Rebuild the map; add the test to `always-run` |
| Modules loaded with `__import__` | `__import__(name)` with a name built at run time | What the module runs on import counts only for the first test that loads it (`importlib.import_module` counts for every test that asks) | Use `importlib.import_module`; add the test to `always-run` |
| A new release number | `__version__` goes from 1.4.0 to 1.5.0, and a test compares the text of a report that holds it without naming the number | Selected: the tests that read the constant, that run a line looking into it (a comparison, `split`), that are given it by a function, or whose code or data files say the old number. Not selected: those that only ran a line passing it on, to a log, a header or a file | Full runs in CI catch it; `always-run` |
| Annotations read by code Impacta does not know | A library that finds a class by itself, without being given it, and reads its annotations | A type named only in annotations counts when the class or function is given to code outside the project (a decorator, a base class, a call), and for the tests that run or name what reads annotations (`get_type_hints`, `inspect.signature`) | `always-run`; full runs in CI catch it |
| Files read where Impacta does not look | A C extension opens a data file itself; a program that is not Python reads one nobody names on its command line | Files are recorded when Python opens, lists or looks for them (`open`, `os.open`, `os.stat`, `os.listdir`, `os.scandir` and what is built on them), in the test's process or in a Python process it starts, and when a test hands them to another program by name. Files opened by native code, or with `io.FileIO`, are not. A file no test was seen reading counts for the tests that name it or its folder; once some test was seen reading it, naming the folder no longer counts | `always-run` for those tests; full runs in CI catch it |
| Code no test ran when it was recorded | A new branch inside an existing function, reached only by a new test | The new test file is selected because it changed; an old test reaching the branch only through new code is not until it runs again | `pytest --impacta-all` now and then; full runs in CI catch it |
| State outside the code | Environment variables, databases, network services | Invisible | `always-run` for those tests, or the full suite |
| A test that depends on another one | A test passes only because an earlier test left a row behind, or took the first value of a shared generator | A change to a function that modifies module state in place (appends to a module's list, fills its dict, rebinds a `global`) selects the tests that read that state, and a change to code behind a value kept for other tests selects those tests (next row). Other shared state (a database, the position of a generator) is not seen: a run points out a failure nothing in the change explains, and `impacta check-order TEST` finds the test it depends on; from then on selecting either runs both | Run `impacta check-order` when Impacta points one out; full runs in CI find the rest |
| Values kept from one test to the next | `functools.lru_cache`, `cached_property`, a global filled on first use, a singleton: only the first test runs the code that makes the value | The code behind the value is followed from what the source says: imported names, methods of `self`, classes, objects seen made from one. A step only the run knows is not: a callback passed as a parameter, `getattr` with a computed name on an unknown object, a method several unrelated classes have on an object of unknown class | Clear the cache in a fixture; `always-run`; full runs in CI catch it |
| Registrations at import time | `@register("pdf")`, a new subclass, a handler added when a module is imported | The table a decorator, a base class or a metaclass of the project fills is found, and the tests that read it are selected. A registry kept by an installed library is not looked into | Usually covered; `always-run` for the tests that list what a library registered |
| Names reached by strings built elsewhere | A registry keyed by name, `operator.attrgetter(name)` | `getattr(obj, name)`, `hasattr`, `vars(obj)` and `obj.__dict__` count as reading every attribute of `obj`; other ways of turning a string into a name are not followed | Add the test to `always-run`; full runs in CI catch it |
| Docstrings read through a library | A docstring a framework reads at run time without a decorator, or under a decorator Impacta does not know | Docstrings under decorators known to read them (click and typer commands, API routes, MCP tools, pytest fixtures) count as code; any other docstring change selects its doctests and the tests that read `__doc__` (or `inspect.getdoc`) themselves | `always-run`; full runs in CI catch it |
| Line numbers | A test compares the line number in a traceback or a log record | Adding a line above a function moves it without changing it: that selects nothing | Do not compare line numbers; `always-run` |

## What Impacta does to stay on the safe side

- Code that runs at import time is followed by the names it rebinds; when it does
  something names cannot describe, the file is handled through the import graph.
  New files and files a partial map does not know are handled there too.
- Packaging and pytest configuration changes run the full suite; a `conftest.py`
  change runs every test below it; a deleted module runs the full suite. A change to
  declared dependencies (pyproject `dependencies`, lock and requirements files) runs
  the full suite once the packages are actually installed: every run compares the
  installed packages with the map's.
- Code a test runs in a child process (`subprocess`, `multiprocessing` with spawn or
  forkserver, a server started by a fixture) is measured and attributed to that test,
  or to the tests using the fixture. So is a child made with fork (the default start
  method on Linux before Python 3.14), on Python 3.12 and later. On Python 3.11 it is
  not, because its pool can stop it at any moment: a test that forks counts as running
  every line of the project modules it had loaded, so any change to them selects it.
- In a monorepo, a package tracks the sibling packages installed in editable mode
  (a uv workspace, `pip install -e ../core`): a change there selects the tests that
  run it.
- A project installed as a copy (`pip install .`, without `-e`) has its tests run that
  copy: it is measured, and what runs there counts for the source file it was made
  from. When the copy and the source differ, Impacta says so and does not take the
  change for tested; when the copy is not the one the map was made with, it runs the
  full suite. A copy it cannot measure (compiled modules, a package the build
  renames) leaves no map, so every run is a full one.
- Every file a test opens to read, every folder it lists and every path it looks for,
  while it runs (in its fixtures, in the hooks of a `conftest.py`, in Python processes
  it starts and while its file is collected too) is recorded: a change to the file, a
  file added to or removed from the folder, or one that appears where a test looked,
  selects the test, however the path was built. That holds for files git ignores too
  (a local `.env`, a generated module). A renamed file counts as gone from its old path.
- What a module or session fixture runs, its teardown included, counts for every test
  that uses it, also when a test asks for it by name (`request.getfixturevalue`).
- The map compares file contents, not commits, so it stays correct on any branch and
  after a rebase. An edit is noticed even when it keeps the file's size and puts its
  modification time back. Tests a change affected that did not run stay pending until they
  run and pass, and a new Python or package version runs the full suite once.
- In CI, every full run checks what selection would have skipped and reports any
  failing test it would have missed. Without a usable map (none yet, or a damaged
  one) a run, on a pull request or not, is of the full suite rather than of a selection
  the import graph alone would make; parallel shards split it between them.
- The map keeps a copy of the project's text files. The content of files that usually
  hold secrets (`.env`, private keys, `credentials.json`), and of files git ignores,
  is left out of it: only a hash is kept, to notice a change.
- The environment is that of the interpreter running the tests: running them with
  another Python or virtual environment than the one the map was made with runs the
  full suite if anything differs.
- A damaged map is put aside (`map.sqlite.damaged`) and the next run tests
  everything to record a new one. Runs side by side on the same project each work
  in a folder of their own.

## What is measured

On the benchmark (56 commits from five libraries and two applications, 141 injected
bugs that the suite detects, 32 of them spread over two or three lines), Impacta
missed none. Both applications are command line tools that keep their state in
SQLite and have suites of a few minutes at most. Web applications backed by a
database server, network calls and suites that take many minutes are not covered. The [benchmark
method](https://github.com/AnaseDouramane/Impacta/blob/main/bench/README.md) explains
how to run it on your own repositories, which is the measurement that matters.

## Other limits

- **Python and pytest only.** Other test runners and languages are out of scope.
- **Child processes run by another interpreter** (a separate virtual environment
  without Impacta) are not measured.
- **On Windows**, a process ended with `terminate()` cannot save what it ran: a
  multiprocessing child counts as running every line of the project modules the test
  had loaded, and a server a fixture stops that way is not attributed.
- **One coverage tracer at a time on Python 3.11.** With `pytest-cov` (or `coverage run`)
  measuring the same run, `pytest --impacta` still selects but cannot update its map for
  that run: add `--no-cov`. The `impacta` commands leave `pytest-cov` out by themselves.
  On Python 3.12 and later both measure, the programs a test starts included.
- **Some changes select far too much.** Nothing is missed, but nothing is saved either.
  Replaying real history found one of SQLAlchemy that selects all of its 29,116 tests,
  where an earlier version selected 72. The cause is not known yet. Changes to code most
  tests run, such as a default setting every object reads, select most of them too.
- **Overhead.** Building the map runs the suite with per-test coverage, which is slower
  than a plain run. Selected runs also record coverage to keep the map up to date.
- **Flaky tests** are detected (both outcomes on the same code) and flagged, not fixed.
