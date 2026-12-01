"""Find the Python files that refer to a changed non-Python file by name."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path, PurePosixPath

_SKIPPED = {"__pycache__", "node_modules", ".git", ".venv", "venv"}


def python_files(root: Path, directories: Iterable[str]) -> list[PurePosixPath]:
    """Every ``.py`` file under ``directories``, relative to ``root``."""
    found: set[PurePosixPath] = set()
    for directory in directories:
        base = root / directory
        if not base.is_dir():
            continue
        for file in base.rglob("*.py"):
            if not _SKIPPED & set(file.relative_to(root).parts):
                found.add(PurePosixPath(file.relative_to(root).as_posix()))
    return sorted(found)


def find_references(
    root: Path, changed: Iterable[str], candidates: Iterable[PurePosixPath]
) -> dict[str, list[str]]:
    """Map each changed file to the candidate files whose source mentions its name.

    The match is on the file name (``tax_rates.json``), which is how code
    usually builds the path to a data file, template or fixture.
    """
    names = {path: PurePosixPath(path).name for path in changed}
    references: dict[str, list[str]] = {path: [] for path in names}
    for candidate in candidates:
        try:
            text = (root / candidate).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for path, name in names.items():
            if name in text and str(candidate) != path:
                references[path].append(str(candidate))
    return references
