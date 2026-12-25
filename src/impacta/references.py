"""Find the Python files that refer to a changed non-Python file by name."""

from __future__ import annotations

import ast
import os
import re
from collections.abc import Collection, Iterable
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath

from impacta.discovery import kept
from impacta.parsing import parse

_SKIPPED = {"__pycache__", "node_modules", ".git", ".venv", "venv"}


def python_files(root: Path, directories: Iterable[str]) -> list[PurePosixPath]:
    """Every ``.py`` file under ``directories``, relative to ``root``."""
    directories = tuple(directories)
    found: list[PurePosixPath] = kept(
        ("python", str(root), directories), lambda: _python_files(root, directories)
    )
    return list(found)


def _python_files(root: Path, directories: tuple[str, ...]) -> list[PurePosixPath]:
    found: set[str] = set()
    for directory in directories:
        base = PurePosixPath(directory)
        if _SKIPPED & set(base.parts):
            continue
        top = os.path.join(root, directory)
        if not os.path.isdir(top):
            continue
        prefix = "" if base.as_posix() == "." else f"{base.as_posix()}/"
        for folder, subfolders, files in os.walk(top):
            subfolders[:] = [name for name in subfolders if name not in _SKIPPED]
            inside = os.path.relpath(folder, top).replace(os.sep, "/")
            at = prefix if inside == "." else f"{prefix}{inside}/"
            found.update(at + name for name in files if name.endswith(".py"))
    return [PurePosixPath(path) for path in sorted(found)]  # strings sort faster


def find_references(
    root: Path,
    changed: Iterable[str],
    candidates: Iterable[PurePosixPath],
    test_paths: Iterable[str] = (),
    known: Collection[str] = (),
) -> dict[str, list[str]]:
    """Map each changed file to the candidate files whose source mentions its name.

    The match is on the file name (``tax_rates.json``), which is how code
    usually builds the path to a data file, template or fixture. A file in
    the test directories also matches, when nothing names the file itself, by
    the distinctive directories it sits in below them: tests often name a
    fixture directory (``custom-extension-pre``) and let the code find the
    files inside. A plain word (``data``, ``unit``) would match too much.

    A folder says nothing more of the ``known`` ones, seen read while the tests
    ran: which tests use what is in it was seen too.
    """
    roots = [PurePosixPath(t) for t in test_paths if t not in ("", ".")]
    changed = list(changed)
    texts: dict[PurePosixPath, str] = {}
    unread = list(candidates)

    def mentioning(path: str, names: list[str]) -> list[str]:
        if unread:  # read once, and only when some name is looked for
            for candidate in unread:
                try:
                    with open(os.path.join(root, candidate), encoding="utf-8") as handle:
                        texts[candidate] = handle.read()
                except (OSError, UnicodeDecodeError):
                    continue
            unread.clear()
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
        if path in known:
            references[path] = found
            continue
        # Every folder counts: code that walks a parent folder (pylint's
        # functional tests) reaches the files of all the folders below it.
        # Code that names the file itself is enough. A path that goes on into
        # another folder below (functional/a/arguments.py) names that file,
        # not this one.
        if folders and not found:
            every = [name for folder in folders for name in folder]
            for mentioner in mentioning(path, every):
                if mentioner not in found and _names_folder_of(
                    root / mentioner, texts[PurePosixPath(mentioner)], file
                ):
                    found.append(mentioner)
        references[path] = found
    return references


def _names_folder_of(candidate: Path, text: str, file: PurePosixPath) -> bool:
    """Whether a path in ``text`` can lead to ``file`` through a folder it sits in.

    Paths are read from the code: ``join(HERE, "functional", "a", "x.py")``,
    ``HERE / "functional" / "toml"``, ``"functional/a/x.py"``, f-strings.
    Anything not a literal can be any part of a path. A folder name alone (a
    fixture root, ``testroot='footnotes'``) leads to every file below it. When
    the code cannot be read, it counts.
    """
    if not candidate.name.endswith(".py"):
        return True
    try:
        tree = parse(text)
    except (SyntaxError, ValueError):
        return True
    parts = file.parts
    folders = {
        index: _directory_aliases(part)
        for index, part in enumerate(parts[:-1])
        if _directory_names(part)
    }
    for path in _paths(tree):
        for k, piece in enumerate(path):
            if piece is None:
                continue
            for index, aliases in folders.items():
                if piece in aliases and _continues(path[k + 1 :], parts[index + 1 :]):
                    return True
    return False


def _directory_aliases(part: str) -> set[str]:
    aliases = {part}
    for prefix in _ROOT_PREFIXES:
        rest = part.removeprefix(prefix)
        if rest != part and len(rest) >= 3:
            aliases.add(rest)
    return aliases


def _continues(rest: list[str | None], below: tuple[str, ...]) -> bool:
    """Whether path pieces after a folder can go on to the parts of a file below it."""
    if not rest:
        return True  # the folder itself
    piece = rest[0]
    if piece is None:
        return True  # anything: it may well be the rest of the path
    if not below:
        return False
    return fnmatch(below[0], piece) and _continues(rest[1:], below[1:])


def _paths(tree: ast.AST) -> list[list[str | None]]:
    """Paths the code builds, as pieces: a string, or None for what is not a literal.

    The pieces of one path are those of a ``join``/``Path``/``joinpath`` call,
    a chain of ``/``, or a single string holding slashes. A string anywhere
    else is a path of its own.
    """
    found: list[list[str | None]] = []
    inside: set[int] = set()  # strings already read as part of a bigger path

    def pieces(node: ast.AST) -> list[str | None]:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            inside.add(id(node))
            return [piece for piece in node.value.split("/") if piece] or [None]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            inside.add(id(node))  # a piece of a longer chain: not a path of its own
            return pieces(node.left) + pieces(node.right)
        if isinstance(node, ast.JoinedStr):
            template = ""
            for value in node.values:
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    inside.add(id(value))
                    template += value.value
                else:
                    template += "\0"  # a value only known at run time
            return [None if "\0" in piece else piece for piece in template.split("/") if piece] or [
                None
            ]
        return [None]

    for node in ast.walk(tree):  # outer nodes come first
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            if id(node) not in inside:
                found.append(pieces(node))
        elif isinstance(node, ast.Call):
            callee = node.func
            name = callee.attr if isinstance(callee, ast.Attribute) else getattr(callee, "id", "")
            if name in ("join", "Path", "PurePath", "PurePosixPath", "joinpath"):
                path: list[str | None] = []
                if name == "joinpath" and isinstance(callee, ast.Attribute):
                    path += pieces(callee.value)
                for arg in node.args:
                    path += pieces(arg)
                found.append(path)
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in inside
        ):
            found.append([piece for piece in node.value.split("/") if piece] or [None])
    return found


def mentions(text: str, name: str) -> bool:
    """Whether ``text`` names ``name`` itself: ``rates.json`` is not in ``tax_rates.json``."""
    if name not in text:
        return False  # most files: no need for the slower search below
    if not name[:1].isalnum():
        return True  # quoted or a path piece: delimited already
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
