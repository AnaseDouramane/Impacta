"""Changes whose effect cannot be traced, so they widen the selection."""

from __future__ import annotations

import tomllib
from collections.abc import Callable, Iterable
from fnmatch import fnmatch
from pathlib import PurePosixPath
from typing import Any

from impacta.git import ChangedFile

# Files that can change how every test behaves: packaging, dependencies,
# interpreter version and pytest configuration.
FULL_SUITE_PATTERNS = (
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "tox.ini",
    "pytest.ini",
    "noxfile.py",
    ".python-version",
    "uv.lock",
    "poetry.lock",
    "pdm.lock",
    "Pipfile",
    "Pipfile.lock",
    "requirements*.txt",
    "constraints*.txt",
)


def is_rule_file(path: str) -> bool:
    """Whether a rule already decides what this file's change means for tests."""
    name = PurePosixPath(path).name
    return name == "conftest.py" or any(fnmatch(name, p) for p in FULL_SUITE_PATTERNS)


# Parts of pyproject.toml that tests cannot see: metadata shown on package indexes,
# and the settings of tools other than the test runner and the build.
_PROJECT_METADATA = {
    "version",
    "description",
    "readme",
    "authors",
    "maintainers",
    "keywords",
    "classifiers",
    "urls",
    "license",
    "license-files",
}
_OTHER_TOOLS = {
    "ruff",
    "mypy",
    "pyright",
    "black",
    "isort",
    "pylint",
    "flake8",
    "codespell",
    "towncrier",
    "bumpversion",
    "commitizen",
    "coverage",
    "docformatter",
    "pydocstyle",
    "interrogate",
    "pyupgrade",
    "repo-review",
    "impacta",
    "tox",
    "ty",
    "basedpyright",
    "pyrefly",
    "typos",
    "vulture",
    "bandit",
    "deptry",
    "cibuildwheel",
    "check-manifest",
    "pyproject-fmt",
    "semantic_release",
    "autopep8",
    "yapf",
    "mdformat",
}

# What only says which packages to install: with the installed packages
# compared on every run, these change nothing until installed.
DEPENDENCY_PATTERNS = (
    ".python-version",
    "uv.lock",
    "poetry.lock",
    "pdm.lock",
    "Pipfile",
    "Pipfile.lock",
    "requirements*.txt",
    "constraints*.txt",
)
_PROJECT_DEPENDENCIES = {"dependencies", "optional-dependencies", "requires-python"}
_DEPENDENCY_TOOLS = {"uv", "pdm"}
# Poetry keeps the package's metadata and dependencies in its own table (rich).
_POETRY_METADATA = _PROJECT_METADATA | {"homepage", "repository", "documentation"}
_POETRY_DEPENDENCIES = {"dependencies", "dev-dependencies", "group", "extras"}

ContentPair = Callable[[str], tuple[str | None, str | None]]


def full_suite_reasons(
    changes: Iterable[ChangedFile],
    contents: ContentPair | None = None,
    *,
    installs_checked: bool = False,
) -> list[str]:
    """Reasons to run every test, one per triggering file.

    With ``contents``, which returns a file before and after the change, a
    ``pyproject.toml`` whose changes are all in metadata or in other tools'
    settings (a version bump, a new linter rule) does not count.

    With ``installs_checked`` (each run compares the installed packages with
    the map's), declared dependencies do not count either: lock and
    requirements files, ``.python-version``, and the dependency parts of
    ``pyproject.toml``. Until installed they change nothing a test sees, and
    once installed the comparison runs every test.
    """
    reasons = []
    for change in changes:
        for path in filter(None, (change.path, change.old_path)):
            name = PurePosixPath(path).name
            if not any(fnmatch(name, pattern) for pattern in FULL_SUITE_PATTERNS):
                continue
            if installs_checked and any(fnmatch(name, p) for p in DEPENDENCY_PATTERNS):
                break
            if (
                name == "pyproject.toml"
                and contents is not None
                and not pyproject_affects_tests(*contents(path), installs_checked=installs_checked)
            ):
                break
            reasons.append(f"{path} changed and can affect every test")
            break
    return reasons


def pyproject_affects_tests(
    before: str | None, after: str | None, *, installs_checked: bool = False
) -> bool:
    """Whether a pyproject.toml change touches what tests can see.

    Dependencies, the Python version, entry points, the build, packaging and
    pytest's own settings can; package metadata and other tools' settings
    cannot. When either version cannot be read, it is assumed that it can.
    """
    if before is None or after is None:
        return True
    try:
        old, new = tomllib.loads(before), tomllib.loads(after)
    except tomllib.TOMLDecodeError:
        return True
    before_relevant, after_relevant = (
        _relevant(old, installs_checked),
        _relevant(new, installs_checked),
    )
    _ignore_added_markers(before_relevant, after_relevant)
    return before_relevant != after_relevant


def _ignore_added_markers(before: dict[str, Any], after: dict[str, Any]) -> None:
    """A registered pytest marker added changes no existing test: only removing one can."""
    for table in (("tool", "pytest", "ini_options"), ("tool", "pytest")):
        old, new = _table(before, table), _table(after, table)
        if old is None or new is None:
            continue
        old_markers, new_markers = old.get("markers"), new.get("markers")
        if (
            isinstance(old_markers, list)
            and isinstance(new_markers, list)
            and set(map(str, old_markers)) <= set(map(str, new_markers))
        ):
            new["markers"] = old_markers


def _table(data: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any] | None:
    for key in keys:
        value = data.get(key)
        if not isinstance(value, dict):
            return None
        data = value
    return data


def _relevant(data: dict[str, Any], installs_checked: bool = False) -> dict[str, Any]:
    relevant = dict(data)
    left_out = _PROJECT_METADATA | (_PROJECT_DEPENDENCIES if installs_checked else set())
    if isinstance(relevant.get("project"), dict):
        relevant["project"] = {k: v for k, v in relevant["project"].items() if k not in left_out}
    if installs_checked:
        relevant.pop("dependency-groups", None)
    if isinstance(relevant.get("tool"), dict):
        other = _OTHER_TOOLS | (_DEPENDENCY_TOOLS if installs_checked else set())
        relevant["tool"] = {k: v for k, v in relevant["tool"].items() if k not in other}
        pytest_table = relevant["tool"].get("pytest")
        if isinstance(pytest_table, dict):
            relevant["tool"]["pytest"] = {
                k: dict(v) if isinstance(v, dict) else v for k, v in pytest_table.items()
            }
        poetry = relevant["tool"].get("poetry")
        if isinstance(poetry, dict):
            skip = _POETRY_METADATA | (_POETRY_DEPENDENCIES if installs_checked else set())
            relevant["tool"]["poetry"] = {k: v for k, v in poetry.items() if k not in skip}
    return relevant


def conftest_scopes(changes: Iterable[ChangedFile]) -> dict[PurePosixPath, str]:
    """Directories whose tests are affected by a changed ``conftest.py``.

    pytest applies a ``conftest.py`` to every test in its directory and the
    directories below it.
    """
    scopes: dict[PurePosixPath, str] = {}
    for change in changes:
        for path in filter(None, (change.path, change.old_path)):
            file = PurePosixPath(path)
            if file.name == "conftest.py":
                scopes[file.parent] = path
    return scopes


def is_in_scope(test_path: str, directory: PurePosixPath) -> bool:
    return directory == PurePosixPath(".") or PurePosixPath(test_path).is_relative_to(directory)
