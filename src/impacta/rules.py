"""Changes whose effect cannot be traced, so they widen the selection."""

from __future__ import annotations

from collections.abc import Iterable
from fnmatch import fnmatch
from pathlib import PurePosixPath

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


def full_suite_reasons(changes: Iterable[ChangedFile]) -> list[str]:
    """Reasons to run every test, one per triggering file."""
    reasons = []
    for change in changes:
        for path in filter(None, (change.path, change.old_path)):
            name = PurePosixPath(path).name
            if any(fnmatch(name, pattern) for pattern in FULL_SUITE_PATTERNS):
                reasons.append(f"{path} changed and can affect every test")
                break
    return reasons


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
