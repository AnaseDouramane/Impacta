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
}

ContentPair = Callable[[str], tuple[str | None, str | None]]


def full_suite_reasons(
    changes: Iterable[ChangedFile], contents: ContentPair | None = None
) -> list[str]:
    """Reasons to run every test, one per triggering file.

    With ``contents``, which returns a file before and after the change, a
    ``pyproject.toml`` whose changes are all in metadata or in other tools'
    settings (a version bump, a new linter rule) does not count.
    """
    reasons = []
    for change in changes:
        for path in filter(None, (change.path, change.old_path)):
            name = PurePosixPath(path).name
            if not any(fnmatch(name, pattern) for pattern in FULL_SUITE_PATTERNS):
                continue
            if (
                name == "pyproject.toml"
                and contents is not None
                and not pyproject_affects_tests(*contents(path))
            ):
                break
            reasons.append(f"{path} changed and can affect every test")
            break
    return reasons


def pyproject_affects_tests(before: str | None, after: str | None) -> bool:
    """Whether a pyproject.toml change touches what tests can see.

    Dependencies, the Python version, entry points, the build, packaging and
    pytest's own settings can; package metadata and other tools' settings
    cannot. When either version cannot be read, it is assumed that it can.
    """
    if before is None or after is None:
        return True
    try:
        return _relevant(tomllib.loads(before)) != _relevant(tomllib.loads(after))
    except tomllib.TOMLDecodeError:
        return True


def _relevant(data: dict[str, Any]) -> dict[str, Any]:
    relevant = dict(data)
    if isinstance(relevant.get("project"), dict):
        relevant["project"] = {
            k: v for k, v in relevant["project"].items() if k not in _PROJECT_METADATA
        }
    if isinstance(relevant.get("tool"), dict):
        relevant["tool"] = {k: v for k, v in relevant["tool"].items() if k not in _OTHER_TOOLS}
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
