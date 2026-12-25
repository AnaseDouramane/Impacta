"""Note the project files a process reads, lists, looks for or hands to a program.

Coverage shows the code a test runs; a data file, a template or a folder of
cases it loads shows only here. ``open``, ``os.open``, ``os.listdir``,
``os.scandir``, ``os.stat`` and a few more are wrapped (pathlib, glob and most
libraries go through them), which costs next to nothing for other calls; an
audit hook would see a few more but run on every audited event in the process.

What is noted belongs to a *context*: the test running, a wider fixture being
set up, a file being collected. It is also kept by the module being imported,
if one is: whoever imports it later depends on what it read.

The process that measures keeps what it noted in memory. Any other (a child
process, a fork) may end at any moment without a word, so it writes each new
thing down at once, for the run to pick up. This module is loaded in those
children too: it must not import pytest.
"""

from __future__ import annotations

import copy
import functools
import json
import os
import re
import shlex
import sys
import threading
from base64 import b64decode
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

READ = "read"  # a file opened to read
LIST = "list"  # a folder listed
SEEN = "seen"  # a path looked for, found or not
TREE = "tree"  # a folder handed to a program that is not measured
CODE = "code"  # any code of the project: a Python child that could not be measured
KINDS = (READ, LIST, SEEN, TREE, CODE)

PYPROJECT = "pyproject.toml"
# Added to the path of a pyproject.toml read by an installed plugin on its own
# account: it looks for its settings, in a [tool] table, and at nothing else.
TOOL_TABLES = " [tool]"

Touched = dict[str, set[str]]  # kind -> paths relative to the project

REPORT = "touched.jsonl"  # what processes other than the measuring one noted
IMPORT_CONTEXT = "@import:"

context = ""  # what is noted belongs to it; nothing is noted without one
importing = ""  # the project module being imported, by path
measuring_children = False  # false when they are left alone (measure-children = false)

# Shared with impacta.coverage_plugin, which needs pytest.
# The context a Python child process records under: the test (or fixture) that
# started it. Read by the child's coverage configuration.
ENV_CONTEXT = "IMPACTA_CONTEXT"
# coverage.py's own start-up hook (a .pth file it installs) measures any Python
# process started while the first names a configuration file, or the second holds
# one; the second wins. With "patch = subprocess" coverage.py sets it itself.
COVERAGE_PROCESS_START = "COVERAGE_PROCESS_START"
COVERAGE_PROCESS_CONFIG = "COVERAGE_PROCESS_CONFIG"
CHILD_CONFIG = "child-coverage.toml"
CHILD_PLUGIN = "impacta.coverage_child"

_found: dict[str, Touched] = {}
_root = ""  # the project root, with a trailing separator
_skip: tuple[str, ...] = ()  # folders under it never recorded (Impacta's store, .git)
_copies: Any = None  # a SourceFinder: installed copies of the project's files
_getframe = sys._getframe  # kept here: a test may take it away for a while
_owner = 0  # the process that keeps what it notes in memory
_sink = ""  # where the others write it
_written: set[tuple[str, str, str]] = set()
_checked: set[str] = set()  # paths looked for in this context already
_wrapped: list[bool] = []

_CODE_SUFFIXES = (".py", ".pyc", ".pyo", ".pyd", ".so", ".dll", ".dylib")


class _Busy(threading.local):
    """Whether this thread is working out what a call means, which makes calls of its own."""

    now = False


_busy = _Busy()
# Taken before a test can replace it: tools that forbid blocking calls in async
# code (blockbuster) make it raise, and what is noted here is not the test's doing.
_getcwd = os.getcwd


def watch(root: str, skip: tuple[str, ...], folder: Path, *, owner: bool) -> None:
    """Start noting, in this process, what is touched under ``root``.

    ``folder`` is the run's work folder. The measuring process is its
    ``owner``; the others leave what they note there.
    """
    global _root, _skip, _owner, _sink
    _root = os.path.join(os.path.abspath(root), "")
    _skip = tuple(os.path.join(os.path.abspath(path), "") for path in skip)
    _owner = os.getpid() if owner else 0
    _sink = str(folder / REPORT)
    if not _wrapped:
        _wrap_calls()
        _wrapped.append(True)


def use_copies(finder: Any) -> None:
    """Take files read in an installed copy of the project for those they were made from."""
    global _copies
    _copies = finder


def enter(name: str) -> str:
    """Note under ``name`` from now on; returns the context until now."""
    global context
    outer = context
    if name != outer:
        context = name
        _checked.clear()
    return outer


def of(name: str) -> Touched:
    """What was noted under a context (or ``@import:<module>``), in this process."""
    return _found.get(name, {})


def contexts() -> list[str]:
    return list(_found)


def read_reports(folder: Path) -> dict[str, Touched]:
    """What the children of a run noted, by context."""
    found: dict[str, Touched] = {}
    for part in sorted(folder.glob(f"{REPORT}.*")):
        try:
            lines = part.read_text(encoding="utf-8").splitlines()
        except (OSError, ValueError):
            continue
        for line in lines:
            try:
                name, kind, path = json.loads(line)
            except ValueError:  # cut short: the process was killed while writing
                continue
            found.setdefault(str(name), {}).setdefault(str(kind), set()).add(str(path))
    return found


def case_names(nodeid: str) -> set[str]:
    """What the id of a case says it is about: ``match_class`` in ``test_it[match_class-3]``."""
    _, bracket, parameters = nodeid.partition("[")
    if not bracket:
        return set()
    return {name for name in _BETWEEN_NAMES.split(parameters.rstrip("]")) if len(name) > 2}


def stem(path: str) -> str:
    return path.rpartition("/")[2].rpartition(".")[0]


_BETWEEN_NAMES = re.compile(r"[\[\]\-/\\.]+")


def merge(into: Touched, more: Mapping[str, Any]) -> None:
    for kind, paths in more.items():
        into.setdefault(kind, set()).update(paths)


# --- the wrapped calls ---------------------------------------------------------


def _wrap_calls() -> None:
    import builtins
    import inspect
    import io
    import pkgutil
    import sqlite3
    import subprocess
    from sqlite3 import dbapi2

    real_scandir = os.scandir
    builtins.open = io.open = _Noting(builtins.open, _seen_open)
    os.open = _Noting(os.open, _seen_os_open)
    os.listdir = _Noting(os.listdir, _seen_listing)
    os.scandir = _Noting(real_scandir, _seen_listing)
    # Python 3.13's glob, which pathlib's glob uses, kept its own os.scandir.
    import glob

    globber = getattr(glob, "_StringGlobber", None)
    held = vars(globber).get("scandir") if globber is not None else None
    if isinstance(held, staticmethod) and held.__func__ is real_scandir:
        globber.scandir = staticmethod(os.scandir)  # type: ignore[union-attr]

    for name in ("stat", "lstat", "access"):
        real = getattr(os, name)
        noting = _Noting(real, _seen_check)
        # shutil and others look the function itself up in these sets.
        for capable in (
            os.supports_dir_fd,
            os.supports_fd,
            os.supports_follow_symlinks,
            os.supports_effective_ids,
        ):
            if real in capable:
                capable.add(noting)
        setattr(os, name, noting)
    for name in ("exists", "lexists", "isfile", "isdir"):
        real = getattr(os.path, name)
        if inspect.isbuiltin(real):  # on Windows, which asks the system directly
            setattr(os.path, name, _Noting(real, _seen_check))

    pkgutil.get_data = _noting(pkgutil.get_data, _seen_resource)
    inspect.getsourcelines = _noting(inspect.getsourcelines, _seen_source)
    # Opened by SQLite's own code, not Python's.
    sqlite3.connect = dbapi2.connect = _Noting(sqlite3.connect, _seen_database)
    os.system = _Noting(os.system, _seen_program)
    subprocess.Popen.__init__ = _noting(  # type: ignore[method-assign]
        subprocess.Popen.__init__, lambda _, *args, **kwargs: _seen_program(*args, **kwargs)
    )


class _Noting:
    """A function written in C, noted before it is called.

    Like the real one, and unlike a Python function, it does not turn into a
    method when a class keeps it as an attribute; pickled, it is the real one.
    """

    def __init__(self, real: Any, note: Callable[..., None]) -> None:
        functools.update_wrapper(self, real)
        self._real = real
        self._note = note

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        if context:
            self._note(*args, **kwargs)
        return self._real(*args, **kwargs)

    def __repr__(self) -> str:
        return repr(self._real)

    def __reduce__(self) -> tuple[Any, ...]:
        return copy.copy, (self._real,)


def _noting(real: Any, note: Callable[..., None]) -> Any:
    @functools.wraps(real)
    def call(*args: Any, **kwargs: Any) -> Any:
        if context:
            note(*args, **kwargs)
        return real(*args, **kwargs)

    return call


# Modules that only carry a file operation out for their caller.
_PLUMBING = {
    "os",
    "posixpath",
    "ntpath",
    "genericpath",
    "pathlib",
    "glob",
    "fnmatch",
    "io",
    "_pyio",
    "codecs",
    "inspect",
    "pkgutil",
    "sqlite3",
    "subprocess",
    "asyncio",
    "shutil",
}
# Callers whose file operations are the test machinery's, not the tests':
# pytest walking folders to collect, the import system, coverage, Impacta, and
# Hypothesis, whose plugin reads every imported module looking for constants.
_MACHINERY = {
    "_pytest",
    "pytest",
    "pluggy",
    "xdist",
    "execnet",
    "coverage",
    "impacta",
    "importlib",
    "zipimport",
    "linecache",
    "tokenize",
    "site",
    "hypothesis",
    "_hypothesis_pytestplugin",
}


# Functions that make a call to see what it returns, not what is there: blockbuster
# opens a folder to learn the type of what os.scandir gives.
_PROBES = {("blockbuster.blockbuster", "_get_os_wrapped_functions")}


def _by_machinery() -> bool:
    frame: Any = _getframe(1)
    while frame is not None:
        name = str(frame.f_globals.get("__name__", ""))
        top = name.split(".", 1)[0]
        if (
            name != __name__
            and top not in _PLUMBING
            and not name.startswith("importlib.resources")  # for whoever asks for the resource
        ):
            return top in _MACHINERY or (name, frame.f_code.co_name) in _PROBES
        frame = frame.f_back
    return False


def _by_a_plugin() -> bool:
    """Whether only installed code is running, in the process of the tests: none of
    the project's, nor of its tests, asked for what is being read."""
    if os.getpid() != _owner or threading.current_thread() is not threading.main_thread():
        return False
    frame: Any = _getframe(1)
    while frame is not None:
        file = str(frame.f_code.co_filename)
        # "<...>" is the import system, or code made from a string: its caller tells.
        if not file.startswith("<") and _of_the_project(file):
            return False
        frame = frame.f_back
    return True


def _of_the_project(file: str) -> bool:
    if _copies and _copies.find(file) is not None:
        return True
    return os.path.join(_getcwd(), file).startswith(_root) and not file.startswith(_installed)


# The environment the tests run in, often kept inside the project (.venv).
_installed = os.path.join(sys.prefix, "")


def _guarded(note: Callable[..., None]) -> Callable[..., None]:
    """``note`` made harmless: it never breaks the call it notes, nor notes its own."""

    @functools.wraps(note)
    def guarded(*args: Any, **kwargs: Any) -> None:
        if _busy.now or not _root:
            return
        _busy.now = True
        try:
            note(*args, **kwargs)
        except Exception:
            return
        finally:
            _busy.now = False

    return guarded


@_guarded
def _seen_open(file: Any, mode: str = "r", *args: Any, **kwargs: Any) -> None:
    if not isinstance(file, int) and ("r" in mode or "+" in mode):
        _note(READ, relative(file))


@_guarded
def _seen_os_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> None:
    if flags & 3 != os.O_WRONLY:
        _note(READ, relative(path))


@_guarded
def _seen_listing(path: Any = None) -> None:
    if not isinstance(path, int):
        _note(LIST, relative("." if path is None else path))


@_guarded
def _seen_check(path: Any, *args: Any, **kwargs: Any) -> None:
    if isinstance(path, int):
        return
    name = os.fspath(path)
    if name in _checked:
        return
    whole = isinstance(name, str) and os.path.isabs(name)
    elsewhere = whole and not name.startswith(_root) and not _copies
    if (elsewhere or _note(SEEN, relative(name))) and whole:
        _checked.add(name)  # a relative one means another path in another folder


@_guarded
def _seen_resource(package: str, resource: str) -> None:
    file = getattr(sys.modules.get(package), "__file__", None)
    if file is None:
        import importlib.util

        spec = importlib.util.find_spec(package)
        file = spec.origin if spec is not None else None
    if file:
        _note(READ, relative(os.path.join(os.path.dirname(file), *resource.split("/"))))


@_guarded
def _seen_source(thing: Any) -> None:
    import inspect

    _note(READ, relative(inspect.getsourcefile(thing) or inspect.getfile(thing)))


@_guarded
def _seen_database(database: Any, *args: Any, **kwargs: Any) -> None:
    name = os.fsdecode(database)
    if name.startswith("file:"):
        from urllib.parse import unquote, urlsplit

        name = unquote(urlsplit(name).path)
    if name and name != ":memory:":
        _note(READ, relative(name))


def _note(kind: str, path: str | None) -> bool:
    # Who asks comes last, as the dearest check, and only for the project's own files.
    if path is None or _by_machinery():
        return False
    if kind == READ and path.rpartition("/")[2] == PYPROJECT and _by_a_plugin():
        path += TOOL_TABLES
    _add(context, kind, path)
    if importing:
        _add(IMPORT_CONTEXT + importing, kind, path)
    return True


def _add(name: str, kind: str, path: str) -> None:
    if os.getpid() == _owner:
        _found.setdefault(name, {}).setdefault(kind, set()).add(path)
        return
    entry = (name, kind, path)
    if entry in _written:
        return
    _written.add(entry)
    line = (json.dumps(entry) + "\n").encode()
    handle = os.open(f"{_sink}.{os.getpid()}", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(handle, line)
    finally:
        os.close(handle)


def relative(path: Any) -> str | None:
    """The path relative to the project, if it is a project file worth recording."""
    name = os.fsdecode(os.fspath(path))
    if name.endswith(_CODE_SUFFIXES[1:]):
        return None
    if not os.path.isabs(name):
        name = os.path.join(_getcwd(), name)
    name = os.path.normpath(name)
    if _copies and (copied := _copies.find(name)) is not None:
        name = copied[1]  # package data read from the installed copy
    if not name.startswith(_root) and name + os.sep != _root:
        return None
    if any(name.startswith(skip) or name + os.sep == skip for skip in _skip):
        return None
    inside = name[len(_root) :].replace(os.sep, "/") or "."
    return None if "__pycache__" in inside else inside


# --- programs ------------------------------------------------------------------

_PYTHON = re.compile(r"(python|pypy)[\d.]*w?(\.exe)?", re.IGNORECASE)
# The interpreter options that take the next word as their value.
_VALUED = ("-X", "-W")


@_guarded
def _seen_program(*args: Any, **kwargs: Any) -> None:
    """Note what a program a test starts depends on, as far as its command line tells.

    A Python child is measured, and notes its own files. One that is not (its
    environment was replaced, ``-S`` leaves coverage.py's hook out, another
    interpreter) may run any code of the project. Of any other program, the
    project files and folders it is given are known.
    """

    def option(name: str, place: int) -> Any:
        return kwargs.get(name, args[place] if len(args) > place else None)

    command = option("args", 0) if "command" not in kwargs else kwargs["command"]
    words = _words(command)
    if not words:
        return
    if _by_machinery():
        return
    cwd = option("cwd", 9)
    folder = os.path.join(_getcwd(), os.fsdecode(cwd)) if cwd is not None else _getcwd()
    given = option("env", 10)
    env: Mapping[Any, Any] = os.environ if given is None else given
    pieces = [piece for word in words for piece in _split(word)]
    program = option("executable", 2)
    if program is not None:
        pieces.insert(0, os.fsdecode(program))
    python = _python_of(pieces)
    measured = python is not None and measuring_children and _is_measured(env)
    paths = list(_project_paths(pieces, folder))
    if python is not None and measuring_children:
        interpreter, options = python
        if os.path.dirname(interpreter) != os.path.dirname(sys.executable):
            search = str(env.get("PYTHONPATH", "")).split(os.pathsep)
            measured = not (
                paths
                or (cwd is not None and relative(folder))
                or any(relative(path) for path in search if path)
            )
        elif any("S" in word for word in options):
            measured = False
        if not measured:
            _note(CODE, ".")
    for path, is_folder in paths:
        if is_folder:
            if not measured and os.path.basename(pieces[0]) not in ("git", "hg"):
                _note(TREE, path)
        elif not (measured and path.endswith(".py")):  # coverage tells which lines it ran
            _note(READ, path)


def _is_measured(env: Mapping[Any, Any]) -> bool:
    """Whether a Python process given these variables records what it runs for Impacta."""
    if ENV_CONTEXT not in env:
        return False
    config = env.get(COVERAGE_PROCESS_CONFIG)
    if config is None:
        started = os.fsdecode(env.get(COVERAGE_PROCESS_START) or "")
        return os.path.basename(started) == CHILD_CONFIG
    return holds_plugin(os.fsdecode(config))


@functools.lru_cache(maxsize=8)
def holds_plugin(config: str) -> bool:
    """Whether a configuration coverage.py packed into a variable loads Impacta's plugin."""
    try:
        return CHILD_PLUGIN.encode() in b64decode(config)
    except ValueError:
        return False


def any_code() -> None:
    """Say that what runs now may run any code of the project, and is not measured."""
    if context:
        _add(context, CODE, ".")


def _words(command: Any) -> list[str]:
    if isinstance(command, str | bytes | os.PathLike):
        return [os.fsdecode(command)]
    return [os.fsdecode(word) for word in command]


def _split(word: str) -> list[str]:
    """The words of a shell command given as one: ``sh -c "python tool.py data.csv"``."""
    if not any(space in word for space in " \t\n") or len(word) > 10_000:
        return [word]
    try:
        return shlex.split(word, posix=os.name != "nt") or [word]
    except ValueError:
        return word.split()


def _python_of(words: list[str]) -> tuple[str, list[str]] | None:
    """The interpreter a command starts, if any, and the options given to it."""
    import shutil

    for index, word in enumerate(words):
        if _PYTHON.fullmatch(os.path.basename(word)) is None:
            continue
        options: list[str] = []
        rest = iter(words[index + 1 :])
        for other in rest:
            if not other.startswith("-") or other == "-":
                break
            if other.startswith(_VALUED):
                if other in _VALUED:
                    next(rest, None)
                continue
            if other.startswith("--"):
                continue
            flags = re.split("[cm]", other, maxsplit=1)
            options.append(flags[0])
            if len(flags) > 1:  # -c code, -m module: the rest is the program's
                break
        return shutil.which(word) or word, options
    # A command installed with a package: a script whose first line names Python.
    path = shutil.which(words[0])
    if path is None:
        return None
    if os.name == "nt":
        beside = os.path.dirname(path) == os.path.dirname(sys.executable)
        return (path, []) if beside else None
    with open(path, "rb") as handle:
        first = handle.readline(300)
    return (path, []) if first.startswith(b"#!") and b"python" in first else None


def _project_paths(words: list[str], folder: str) -> Iterator[tuple[str, bool]]:
    """The project files and folders a command line names, and whether each is a folder."""
    for word in words:
        for part in dict.fromkeys((word, word.partition("=")[2])):
            if not part or part.startswith("-") or len(part) > 1000:
                continue
            full = os.path.join(folder, part)
            inside = relative(full)
            if inside is None:
                continue
            if os.path.isdir(full):
                yield inside, True
            elif os.path.isfile(full):
                yield inside, False
