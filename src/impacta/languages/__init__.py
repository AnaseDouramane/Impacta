"""What Impacta needs to know about a programming language and its test runner.

Most of Impacta does not depend on the language: the coverage map, the
diff from git, how changed lines select tests, ordering, the time budget,
sharding, CI, the MCP server and the model fallback. What does is behind
the two classes here:

- ``Language`` says which files are tests, how a file maps to a module,
  how to run tests while recording which lines each one executes, and
  which changes (a dependency file, a test runner setting) affect every test.
- ``Analysis`` is the static view of one project at one moment: the import
  graph, and the finer analyses a language may offer on top of it.

Test ids follow one format whatever the language: the test file's path
relative to the project root, then ``::`` and the test's name inside it
(``tests/test_cart.py::test_total``, ``tests/test_cart.py::TestCart::test_add``).
A path alone stands for every test in the file.

Only Python is implemented. The optional methods have defaults that make
the engine fall back to the import graph, so a new language can start with
the required ones and add the rest when its benchmark shows the need.
"""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from impacta.config import Config
    from impacta.coverage_select import FunctionSpan
    from impacta.git import ChangedFile, FileLineChanges
    from impacta.graph import DependencyGraph
    from impacta.results import CoverageRun
    from impacta.store import CoverageMap, CoverageSnapshot

# Reads a changed file before (at the base) and after (in the working tree).
ContentPair = Callable[[str], tuple[str | None, str | None]]


class Language(ABC):
    """One programming language with its test runner."""

    name: str
    # Where code and tests are when the settings do not say.
    default_source_paths: tuple[str, ...] = ("src",)
    default_test_paths: tuple[str, ...] = ("tests",)

    # Files and modules -----------------------------------------------------

    @abstractmethod
    def source_files(self, root: Path, directories: Iterable[str]) -> list[PurePosixPath]:
        """Every file of this language under ``directories``, relative to ``root``."""

    @abstractmethod
    def test_files(self, root: Path, test_paths: Iterable[str]) -> list[PurePosixPath]:
        """The files the test runner collects tests from."""

    @abstractmethod
    def is_test_file(self, path: PurePosixPath) -> bool:
        """Whether the runner would collect tests from a file with this path."""

    @abstractmethod
    def module_for_path(self, path: str, config: Config) -> str | None:
        """The project module a source file defines, or None if it defines none."""

    def is_source_file(self, path: str, config: Config) -> bool:
        """Whether a file is project code that tests run, rather than a test or test setup."""
        file = PurePosixPath(path)
        return not self.is_test_file(file) and self.module_for_path(path, config) is not None

    def tests_in_file(self, source: str) -> list[str]:
        """Names of the tests a test file defines, as they appear after ``::`` in test ids."""
        return []

    def function_spans(self, source: str) -> list[FunctionSpan]:
        """Where each function's signature and body sit in ``source``.

        A changed signature then selects the tests that run the body instead
        of every test that loads the file.
        """
        return []

    def docstring_lines(self, source: str) -> set[int]:
        """Lines of ``source`` that only document: they run nothing a test sees,
        except doctests, which are collected from them."""
        return set()

    def read_docstring_lines(self, config: Config) -> Callable[[str], set[int]]:
        """For a source, the docstring lines whose text something may read at run time."""
        return lambda source: set()

    def inert_signature_lines(self, old: str, new: str, lines: set[int]) -> set[int]:
        """Of the changed ``lines`` of ``old``, the signature lines whose change runs
        nothing new when the function is defined: only its callers can see it."""
        return set()

    # Static analysis -------------------------------------------------------

    @abstractmethod
    def analyze(self, config: Config, *, cache: bool = True) -> Analysis:
        """The static view of the project as it is now, with ``cache`` for repeated runs."""

    # Running tests ---------------------------------------------------------

    @abstractmethod
    def run_with_coverage(
        self,
        config: Config,
        tests: Sequence[str] = (),
        *,
        runner: str | None = None,
        args: Sequence[str] = (),
        timeout: float | None = None,
        cancel: threading.Event | None = None,
    ) -> CoverageRun:
        """Run ``tests`` (all when empty) and record the lines each one executes.

        ``runner`` is what runs them (for Python, the interpreter), the
        language's own default when None. ``args`` go to the
        test runner unchanged.
        """

    @abstractmethod
    def read_coverage(self, run: CoverageRun, config: Config) -> CoverageSnapshot:
        """The lines each test executed in ``run``, with paths relative to the project root."""

    @abstractmethod
    def runs_whole_suite(self, args: Sequence[str]) -> bool:
        """Whether a run with these runner arguments runs every test."""

    # Rules -----------------------------------------------------------------

    @abstractmethod
    def is_rule_file(self, path: str) -> bool:
        """Whether a rule decides what a change to this file means for the tests."""

    @abstractmethod
    def full_suite_reasons(
        self,
        changes: Iterable[ChangedFile],
        contents: ContentPair | None = None,
        *,
        installs_checked: bool = False,
    ) -> list[str]:
        """Reasons to run every test: dependency files, runner settings, the language version.

        ``installs_checked`` says each run compares the installed packages
        with the map's: then a change to the declared dependencies matters
        only once installed, and that comparison catches it.
        """

    def scopes(self, changes: Iterable[ChangedFile]) -> dict[PurePosixPath, str]:
        """Directories whose every test a change affects (a changed ``conftest.py``), with why."""
        return {}


class Analysis(ABC):
    """What a language can tell about a project's code without running it."""

    language: Language
    config: Config

    @property
    @abstractmethod
    def graph(self) -> DependencyGraph:
        """Which project modules import which."""

    @abstractmethod
    def reach_of_test_file(self, test_file: PurePosixPath) -> set[str]:
        """The project modules that run when the runner loads ``test_file``."""

    def reach_into(self, test_file: PurePosixPath, modules: set[str]) -> set[str]:
        """Which of ``modules`` run when the runner loads ``test_file``."""
        return self.reach_of_test_file(test_file) & modules

    def save(self) -> None:  # noqa: B027 - nothing to save by default
        """Keep what is worth reusing on the next run (parsed files, say)."""

    def trace_releases(
        self, store: CoverageMap, line_changes: Sequence[FileLineChanges]
    ) -> dict[str, list[str]]:
        """Tests that can tell a new release number from the old one, with their reasons.

        A file where nothing else changed is left with no changed line.
        """
        return {}

    def trace_fallbacks(
        self,
        store: CoverageMap,
        line_changes: Sequence[FileLineChanges],
        fallback: dict[str, str],
        signatures: Collection[str] = (),
    ) -> dict[str, list[str]]:
        """Follow, more finely than the import graph, files the map answers only at file level.

        ``fallback`` maps such files to why the map could not answer. A file
        followed here is removed from it; one that cannot be gets the reason
        appended. ``signatures`` are files where a function's signature
        changed: whatever looks at it by name is followed too. Returns the
        tests selected, with their reasons.
        """
        return {}

    def trace_state_writes(
        self, store: CoverageMap, line_changes: Sequence[FileLineChanges]
    ) -> dict[str, list[str]]:
        """Tests that read state a changed function modifies, with their reasons."""
        return {}

    def tests_reading_lines(
        self, store: CoverageMap, path: str, lines: set[int], names: Collection[str]
    ) -> list[str] | None:
        """Tests that read what ``lines`` of a file, run when it loads, make of ``names``.

        ``lines`` say one of these names of a file: a constant or an attribute holding
        it. None when it cannot be told, and any test using the file may.
        """
        return None

    def trace_kept_values(
        self,
        store: CoverageMap,
        lines: Mapping[str, set[int]],
        readers: Collection[str],
        starters: Collection[str],
        chosen: Collection[str],
        finders: Collection[str] = (),
    ) -> dict[str, str]:
        """Tests given a value that changed code made for another test, from a cache, with why.

        ``lines`` are the changed lines of each file, as the map numbers them;
        ``readers`` the tests seen reading a changed file, ``finders`` those of them
        that looked where one came or went, and ``starters`` those that ran a program
        which may use one. The tests ``chosen`` are left out.
        """
        return {}

    def function_body_lines(self, source: str) -> set[int] | None:
        """Lines inside function bodies, at any depth; None when the language cannot tell.

        A change outside them (an import, a constant, a decorator, a new
        definition) runs when the file loads and can reach any test using it.
        """
        return None

    def loads_differently(self, before: str, after: str, *, alone: bool = False) -> bool:
        """Whether importing the file runs other code than before, which could fail.

        ``alone`` when nothing imports the file, as with most test files: a function
        deleted from it that it does not name any more cannot make it fail.
        """
        return False

    def tests_holding(self, test_file: str, source: str, lines: set[int]) -> list[str]:
        """Test ids of the tests in ``source`` that contain any of ``lines``."""
        return []

    def tests_reached(
        self,
        test_file: str,
        source: str,
        lines: set[int],
        before: tuple[str, set[int]] | None,
    ) -> list[str] | None:
        """The tests an edit to ``lines`` of a test file reaches, or None for the whole file.

        ``before`` is the file's earlier source and the lines changed in it.
        """
        return None

    def helper_dependents(
        self,
        changes: Sequence[ChangedFile],
        line_changes: Sequence[FileLineChanges] = (),
        read_before: Callable[[str], str | None] | None = None,
    ) -> tuple[dict[str, str], dict[PurePosixPath, str]]:
        """Tests affected by changed test helpers: test files with why, and directories with why.

        A helper is test code that is not a test: a file among the tests
        that is not a test file, or code outside the tests in a test file.
        ``line_changes`` says which lines changed, when the map knows, and
        ``read_before`` reads a file as it was where those lines were counted.
        """
        return {}, {}


_LANGUAGES: dict[str, Callable[[], Language]] = {}
_INSTANCES: dict[str, Language] = {}


def _python() -> Language:
    from impacta.languages.python import PythonLanguage

    return PythonLanguage()


_LANGUAGES["python"] = _python


def register(name: str, factory: Callable[[], Language]) -> None:
    """Make a language available as ``language = "<name>"`` in the configuration."""
    _LANGUAGES[name] = factory
    _INSTANCES.pop(name, None)


def names() -> tuple[str, ...]:
    """The languages that can be configured."""
    return tuple(_LANGUAGES)


def get_language(name: str) -> Language:
    """The language registered under ``name``."""
    if name not in _LANGUAGES:
        raise KeyError(f"unknown language {name!r}; known: {', '.join(names())}")
    if name not in _INSTANCES:
        _INSTANCES[name] = _LANGUAGES[name]()
    return _INSTANCES[name]


def language_for(config: Config) -> Language:
    """The language of the project ``config`` describes."""
    return get_language(config.language)
