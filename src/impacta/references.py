"""Find the Python files that refer to a changed non-Python file by name."""

from __future__ import annotations

import re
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
    root: Path,
    changed: Iterable[str],
    candidates: Iterable[PurePosixPath],
    test_paths: Iterable[str] = (),
) -> dict[str, list[str]]:
    """Map each changed file to the candidate files whose source mentions its name.

    The match is on the file name (``tax_rates.json``), which is how code
    usually builds the path to a data file, template or fixture. A file in
    the test directories also matches, when nothing names the file itself, by
    the distinctive directories it sits in below them: tests often name a
    fixture directory (``custom-extension-pre``) and let the code find the
    files inside. A plain word (``data``, ``unit``) would match too much.
    """
    roots = [PurePosixPath(t) for t in test_paths if t not in ("", ".")]
    changed = list(changed)
    texts: dict[PurePosixPath, str] = {}
    for candidate in candidates:
        try:
            texts[candidate] = (root / candidate).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue

    def mentioning(path: str, names: list[str]) -> list[str]:
        return [
            str(candidate)
            for candidate, text in texts.items()
            if str(candidate) != path and any(mentions(text, name) for name in names)
        ]

    references: dict[str, list[str]] = {}
    for path in changed:
        file = PurePosixPath(path)
        # The folders it sits in below the test directories.
        folders = [
            names
            for test_root in roots
            if file.is_relative_to(test_root)
            for part in reversed(file.relative_to(test_root).parent.parts)
            if (names := _directory_names(part))
        ]
        # A common file name (index.rst, conf.py) says little when its folder
        # can be looked for instead.
        names = [file.name] if _distinctive(file.stem) or not folders else []
        found = mentioning(path, names) if names else []
        # Every folder counts: code that walks a parent folder (pylint's
        # functional tests) reaches the files of all the folders below it.
        # Code that names the file itself is enough.
        if folders and not found:
            every = [name for folder in folders for name in folder]
            found += [f for f in mentioning(path, every) if f not in found]
        references[path] = found
    return references


def mentions(text: str, name: str) -> bool:
    """Whether ``text`` names ``name`` itself: ``rates.json`` is not in ``tax_rates.json``."""
    if not name[:1].isalnum():
        return name in text  # quoted or a path piece: delimited already
    return re.search(rf"(?<![\w.-]){re.escape(name)}", text) is not None


def reference_names(path: str, test_paths: Iterable[str] = ()) -> list[str]:
    """Every way ``find_references`` looks for ``path``: its name and its folders' names."""
    file = PurePosixPath(path)
    names = [file.name]
    for test_root in (PurePosixPath(t) for t in test_paths if t not in ("", ".")):
        if file.is_relative_to(test_root):
            for part in file.relative_to(test_root).parent.parts:
                names += _directory_names(part)
    return names


_ROOT_PREFIXES = ("test-", "test_", "tests-", "tests_")


def _directory_names(part: str) -> list[str]:
    """How code may name a fixture folder: in full, or quoted without a "test-" prefix.

    Sphinx's tests name ``tests/roots/test-footnotes`` as ``testroot='footnotes'``.
    """
    # As a string or a piece of a path: "functional" also appears in prose, and
    # "_primer" in every import of pylint.testutils._primer.
    names = [f"'{part}'", f'"{part}"', f"/{part}", f"{part}/"] if _distinctive(part) else []
    for prefix in _ROOT_PREFIXES:
        rest = part.removeprefix(prefix)
        if rest != part and len(rest) >= 3:
            names += [f"'{rest}'", f'"{rest}"']
    return names


def _distinctive(name: str) -> bool:
    """A directory name specific enough to look for in code: not a plain short word."""
    return len(name) >= 10 or any(ch in name for ch in "-_.") or any(ch.isdigit() for ch in name)
