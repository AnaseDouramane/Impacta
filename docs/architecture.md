# How it works

Impacta answers one question: given the changes since the tests last ran, which
tests can notice them? It combines two sources of evidence and a set of rules, and it
always errs towards running more. Then it keeps its map up to date with what the
selected tests ran.

```mermaid
flowchart LR
    diff["diff with the files<br/>the map recorded"] --> lines["changed lines"]
    diff --> files["changed files"]
    lines --> cov["coverage map<br/>(which test ran which line)"]
    cov -->|"body lines"| tests["selected tests"]
    cov -->|"import-time code"| names["bindings<br/>(what it rebinds, who reads it)"]
    names --> tests
    names -->|"side effects"| graph["import graph<br/>(who imports whom)"]
    cov -->|"new or unknown files"| graph
    files --> graph
    graph --> tests
    files --> refs["name tracing<br/>(data, templates, fixtures)"]
    refs --> tests
    refs -->|"nothing names it"| llm["optional model<br/>(can only add)"]
    llm --> tests
    files --> rules["rules<br/>(dependencies, conftest)"]
    rules --> tests
    tests --> order["order: failures, new, fastest"]
    order --> run["run, then fold<br/>the coverage back in"]
    run -.-> cov
```

## The coverage map

The first `pytest --impacta` (or `impacta map build`) runs the suite with a small
pytest plugin. Before each test it switches the *context* lines are recorded under to the
test's node id, so every executed line is recorded against the test that ran it.
On Python 3.12 and later the plugin sees the lines itself, through `sys.monitoring`:
only the project's functions that ran in a test are watched again in the next one, and
nothing is written to disk before the end, except by a forked child, which can be
stopped at any moment and puts each line down as it runs. On Python 3.11, and in the
programs a test starts, coverage.py's tracer does it. Which files count is
coverage.py's judgement in both.
When something else measures those programs too (`pytest-cov`, `patch = subprocess`),
its configuration stays as it is, with Impacta's plugin added: the plugin records on its
own, line by line as for a forked child.
Lines that run outside any test, which is mostly module-level code executed at
import, are kept apart, and so is the setup of session and module fixtures, which
then counts for every test that uses them.

The map lives in `.impacta/map.sqlite`. Lines are stored per test and per file as
coverage.py *numbits*, a compact bit set, so finding the tests that run any of a set
of lines is one indexed query. Next to them the map keeps the project as it recorded
it: every file's path, content hash, size and modification time, and the text of each
(compressed, once per distinct content). That copy is what changes are measured
against, so neither git nor a commit is needed.

## Finding the changes

Comparing the files on disk with that copy gives the changed files; a file whose size
and modification time are unchanged is not even read, the way git's index works. A
deleted file and an added one with at least half their lines in common are a rename.
For each changed file, the stored text and the current one are diffed with git's
diff algorithm (`git diff --no-index`, which needs no repository; Python's difflib
when git is not installed). With `--base REF`, only the files changed since that git
ref are kept, which is how CI asks about a pull request alone.

## From a diff to tests

1. **Line numbers.** The diff is taken from the map's copy of each file, so changed
   line numbers match what the map recorded. New code in a function has no old line,
   so the code around it counts: the statement that follows it in the same block, which
   ran for the same tests; with none, the one before it, or the header of the block. The
   lines right beside it would not do: a blank line, a comment or the end of a branch not
   taken says nothing about who gets there.
2. **Lines inside function bodies** select exactly the tests that ran them, and those
   that depend on a module whose import ran them, below.
3. **A changed function signature** selects the tests that run the function's body:
   every call runs the body, and calls are what a signature change affects. When a
   default value changed and the body also ran on import, what was made there counts too.
4. **Everything else that runs at import time** (imports, constants, class
   attributes, decorators) is followed by what it rebinds, below.
5. **A source file the map never saw**, when the map comes from a run of the whole
   suite, was never imported by any test: changing it selects nothing by itself.
   New files, and files a partial map does not know, go to the import graph.
6. **The import graph** is built from the source with `ast`, never by importing it.
   Relative imports are resolved, re-exports followed, imports under
   `if TYPE_CHECKING:` ignored, and a package's `__init__` counts as imported by
   everything inside it. A test is selected when it imports, directly or not, a
   changed module. Parsed imports are cached by file content hash.
7. **Non-Python files** are traced to the code that names them; for the rest an
   optional model can add tests, never remove them.
8. **Rules** widen the selection for what nothing can trace: dependency and packaging
   changes run the full suite, a `conftest.py` selects its directory, a deleted module
   runs the full suite. A `pyproject.toml` change counts only when tests can see it:
   dependencies, Python version, entry points, the build, pytest settings. A version
   bump or a new linter rule does not.

## Library code run by importing the tests

A test file that says `@app.get("/items")` at module level runs the library's routing
code when it is imported: once, before any of its tests. A helper such as
`tests/main.py`, or an example application the tests load, does so for whoever
imports it first, and the others find it loaded.

While a module of the project is imported, the lines that run are recorded under a
context naming it, along with what loaded it. After the run, each test gets the lines
of the modules it depends on: its own file, the `conftest.py` files above it, and
everything those import, directly or not. Import statements are read from the source;
modules named at run time (`importlib.import_module(name)`) are noted as they are
asked for. A module pytest loads by itself, such as a plugin, counts for every test.

What a library module runs inside its own package on import is not handed out this
way, since every test would get it: a change there is followed by name, as below,
through the functions that call it on import too.

## Files

While a test runs, the files Python opens, the folders it lists and the paths it looks
for are recorded next to its coverage, in the processes it starts too. What a module
reads while it is imported counts for the tests that use the module. A change to a file
selects the tests that read it; a file that appears selects those that looked for it or
listed its folder. Files git ignores are followed from the first run that reads them.

## Values kept between tests

The first test to call a cached function runs the code behind it; the next ones get the
value, and coverage shows none of that code for them. Impacta reads the source for
functions that keep what they make (`lru_cache`, `cached_property`, a global or an
attribute filled on first use, a `__getattr__` that sets on the object what it was asked
for, a singleton's `__new__`). When a changed line may have gone into a kept value, the
tests that asked for that value are selected as well.

To tell which code goes into it, the calls are followed from the function that keeps
the value, as far as the source is certain (imported names, methods of `self`, objects
seen made from a class) and only through lines that ran in the tests that made the
value. A call the source cannot settle is not followed: guessing every method of that
name would select almost every test of a large project.

What ran decides the rest. A value that tests share is made by a few of them, the first
that ask. When more than ten tests made one, the changed code counts if most of them ran
it, or if it is at most three certain calls away from the function that keeps the value.
A test that makes an object is taken to use its own, not one that another test filled.

## Changes that carry nothing further

Two kinds of change are followed on their own, because by name they would reach almost
every test and change what almost none of them does:

- **A type named only in annotations.** `def find(self) -> Item` does the same whatever
  became of `Item`, unless something reads the annotation. The function counts as changed
  when it, its class or a subclass is given to code outside the project: a decorator, a
  base class, an argument. Otherwise the change goes to the tests that ran a line reading
  annotations (`get_type_hints`, `inspect.signature`, `singledispatch`) or name one.
- **A release number.** When all that changed in a file is a string such as
  `__version__ = "1.4.0"`, Impacta follows the number and the text made with it, and tells
  code that looks into it (a comparison, a method, an index) from code that hands it on
  (an argument to a library, a header, an f-string). Tests that ran the first kind, that
  read the number, or whose files say the old one are selected. When code run on import
  looks into it, the change is followed like any other.

## Registrations

`@register("pdf")` or a new subclass changes a table that lives in another module.
Impacta looks at the code behind the decorators, base classes and metaclasses of the
definitions that changed, finds the names it modifies, and follows those names too.

## Import-time changes, by name

Code at module level runs once, at import, outside any test, so the coverage map
cannot say which tests depend on it. What it does is bind names. Impacta compares the
file before and after the change and finds the names whose binding changed:

- an import counts only for the names it adds, removes or takes from elsewhere, so
  adding `reduce` to `from functools import partial` rebinds `reduce` alone;
- an assignment rebinds its targets, a `def` or `class` its name, a method call on
  one of the module's objects (`MAPPING.update(...)`) that object;
- a value set in the body of a class (`template = "page.html"`) is followed by its own
  name, like a method. It rebinds the class when something else may use it: a library the
  class extends or is given to, a decorator or base that makes something of the whole body
  (`dataclass`, `Enum`), a template that names it, code run on import, a value a call made;
- a method that comes or goes is followed by its own name: the tests that ran it, and
  those that reach code asking an object for it. It rebinds its class when code that does
  not show the name may call it: Python (`__eq__`), a library the class extends, a
  decorator, a base class that has to have it (`abstractmethod`), or code run on import
  that goes through all a class has (a metaclass, `dir(cls)`);
- what stands under `if TYPE_CHECKING:` binds nothing, since it never runs;
- a changed decorator or signature also selects the tests that run the function.

Then it follows the names. In the changed module and in every module that can see the
change (through `from m import name`, `m.name` or a re-export), a function that reads
a rebound name is a reader, and the tests that ran its body are selected. Module-level
code that reads one rebinds names of its own, followed the same way. In the tests,
helpers and fixtures are followed by name too: a test that reads a rebound name, calls
a helper that does, or requests a fixture that does, is selected; an autouse fixture
that does selects its whole scope. The same analysis narrows an edited test file to
the tests its change reaches.

When a change does something bindings cannot describe (a function called for its
effect, `os.environ` set at import, a star import), the file falls back to the import
graph, and the reason says so.

## Keeping the map up to date

Every run moves the map forward to the project as it was when the run started:

- the tests that ran replace their coverage with what they ran now;
- every other test keeps its lines, renumbered through the same diff selection used:
  an unchanged line keeps its tests wherever it moved, and a renamed file keeps its
  coverage under the new name;
- a changed line keeps only the tests that ran it again. The others cannot simply be
  dropped, so every test the change affected that did not run is **pending**: it is
  selected run after run, with the reason it was owed, until it runs and passes.

That last rule is what makes updating safe. A test is owed a run when a change
selected it but `-k`, `-m`, a path or `--deselect` left it out, a `-x` stop never
reached it, a time budget dropped it, it failed, or its file could not be imported.
Impacta knows which, because the plugin records everything pytest collected before
anything was deselected: a selected test counts as run only if every collected test
it names ran. A test that was deleted settles nothing and is dropped from the map.

A few more checks keep the map honest:

- if a measured file changes while the tests run, the map is not updated from that
  run (which version did the tests import?);
- the map records the interpreter and the installed packages the tests ran with; a
  different Python or an upgraded, added or removed package runs the full suite once.
  Reading package metadata is skipped while the interpreter and its `site-packages`
  directories are untouched, so the check costs microseconds;
- when the tests import an installed copy of the project (`pip install .`), the copy is
  measured and its lines count for the source files. Where the two differ, the map
  remembers the copy's content: a change on either side runs the full suite. A run
  whose copy is behind the source does not move the map (`installed.py`);
- `--impacta-env NAME` (or `IMPACTA_ENV`) keeps a separate map per environment, for
  tox environments or a CI matrix;
- in CI, every full run first asks what a selected run would have picked, then
  reports any failing test it would have skipped.

The [chain benchmark](validation.md) follows real history this way, never rebuilding
the map, and compares it at the end with one recorded from scratch.

## Ordering and budgets

Tests that failed last time run first, then tests never run before, then the rest from
fastest to slowest, so a failure shows up as early as possible. With a time budget,
tests are ranked by risk: a recent failure, a new test, a changed line it runs (line
evidence counts more than import evidence), with flaky tests counted less.

## Languages

Most of Impacta does not depend on Python: the map, the diff, how changed lines
select tests, ordering, budgets, shards, CI, the MCP server and the model step.
What does sits behind two classes in `impacta.languages`:

- `Language` says which files are tests and which are source, how a file maps to
  a module, how to run tests while recording the lines each one executes, and
  which changes (dependency files, runner settings) affect every test.
- `Analysis` is the static view of a project: its import graph and which modules
  a test file loads. It may also offer finer analyses: following import-time
  changes by name, narrowing an edited test file to the tests the edit reaches,
  and finding the tests that use a changed helper.

The finer analyses are optional. Without them a change falls back to the import
graph: fewer tests skipped, none missed. Test ids keep one format in every
language, `path/to/test_file::name`, so the map and the selection never need to
know which language they hold.

Python (`languages/python.py`) is the one language implemented. Another is
added by implementing the required methods and registering it with
`impacta.languages.register`; the `language` setting chooses it.

## Code map

| Module | Role |
| --- | --- |
| `languages/` | What depends on the language: `python.py` |
| `coverage_plugin.py`, `coverage.py` | Python: run pytest with per-test contexts |
| `recorder.py` | Python 3.12+: the lines each context runs, through `sys.monitoring` |
| `reaching.py` | Python: the old lines that say which tests get to new code |
| `installed.py` | Python: find installed copies of the project and compare them with its source |
| `imports.py`, `graph.py`, `discovery.py`, `cache.py` | Python: the import graph |
| `importing.py` | Python: give each test the lines run by importing the modules it uses |
| `bindings.py`, `import_time.py`, `test_changes.py`, `registering.py` | Python: following names |
| `kept_values.py`, `keeping.py`, `calling.py` | Python: values one test makes and others are given |
| `hints.py`, `release.py` | Python: changes that carry nothing further |
| `touches.py` | Python: files a test reads, lists or looks for |
| `sensitive.py` | Files and lines likely to hold secrets |
| `store.py`, `status.py`, `results.py` | The SQLite map, its freshness, run results |
| `git.py` | Changed files and line ranges |
| `coverage_select.py`, `selectors.py`, `engine.py` | Selection |
| `rules.py`, `noncode.py`, `references.py`, `llm/` | What the graph cannot see |
| `ordering.py`, `budget.py`, `sharding.py` | Order, budgets, shards |
| `cli.py`, `pytest_plugin.py`, `mcp_server.py`, `ci.py` | The ways in |
