"""Find the Python modules and test files of a project."""

from __future__ import annotations

import os
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath
from typing import Any

SKIPPED_DIRS = {"__pycache__", "node_modules", "site-packages", "build", "dist", "venv"}


@dataclass(frozen=True)
class Module:
    """A Python module that belongs to the project."""

    name: str
    path: PurePosixPath  # relative to the project root
    is_package: bool = False


def module_name(relative_path: PurePosixPath) -> str | None:
    """Return the dotted module name for a path relative to a source root.

    ``shop/money.py`` becomes ``shop.money`` and ``shop/__init__.py`` becomes
    ``shop``. Returns ``None`` for files that cannot be imported by name.
    """
    if relative_path.suffix != ".py":
        return None
    parts = [*relative_path.parent.parts, relative_path.stem]
    if parts[-1] == "__init__":
        parts.pop()
    if not parts or not all(part.isidentifier() for part in parts):
        return None
    return ".".join(parts)


def import_roots(root: Path, source_paths: Iterable[str]) -> tuple[str, ...]:
    """The directories module names are counted from, one per source path.

    A source path is usually the directory that holds packages (``src``). When it
    is a package itself (``source-paths = ["mypkg"]`` in a flat layout), its
    modules are still imported as ``mypkg.module``, so names are counted from the
    directory above the outermost package.
    """
    roots: list[str] = []
    for source in source_paths:
        path = PurePosixPath(source)
        while path != PurePosixPath(".") and (root / path / "__init__.py").is_file():
            path = path.parent
        if path.as_posix() not in roots:
            roots.append(path.as_posix())
    return tuple(roots)


# Walks of the project already made, while ``walks_kept()`` is in effect.
_kept: ContextVar[dict[Any, Any] | None] = ContextVar("impacta_walks", default=None)


@contextmanager
def walks_kept() -> Iterator[None]:
    """Walk each folder once until the block ends: one selection sees one set of files."""
    token = _kept.set({}) if _kept.get() is None else None
    try:
        yield
    finally:
        if token is not None:
            _kept.reset(token)


def kept(key: Any, compute: Any) -> Any:
    """``compute()``, or what it gave for ``key`` earlier inside ``walks_kept()``."""
    memo = _kept.get()
    if memo is None:
        return compute()
    if key not in memo:
        memo[key] = compute()
    return memo[key]


def discover_modules(root: Path, source_paths: Iterable[str]) -> dict[str, Module]:
    """Map every importable module under the source paths to its file."""
    source_paths = tuple(source_paths)
    found: dict[str, Module] = kept(
        ("modules", str(root), source_paths), lambda: _discover_modules(root, source_paths)
    )
    return dict(found)


def _discover_modules(root: Path, source_paths: tuple[str, ...]) -> dict[str, Module]:
    modules: dict[str, Module] = {}
    placed: set[str] = set()  # src/shop/a.py is shop.a, not src.shop.a too
    for source, import_root in zip(
        source_paths, _import_root_each(root, source_paths), strict=True
    ):
        source_root = PurePosixPath(source)
        below = (
            source_root.relative_to(import_root).as_posix()
            if import_root != "."
            else source_root.as_posix()
        )
        for relative in _python_files_below(os.path.join(root, source)):
            inside = relative if below == "." else f"{below}/{relative}"
            name = module_name(PurePosixPath(inside))
            path = relative if source_root.as_posix() == "." else f"{source_root}/{relative}"
            if name is None or name in modules or path in placed:
                continue
            placed.add(path)
            modules[name] = Module(
                name=name,
                path=PurePosixPath(path),
                is_package=relative.rsplit("/", 1)[-1] == "__init__.py",
            )
    return dict(sorted(modules.items()))


def _import_root_each(root: Path, source_paths: tuple[str, ...]) -> list[str]:
    return [import_roots(root, [source])[0] for source in source_paths]


def module_for_path(path: str, source_paths: Iterable[str], root: Path | None = None) -> str | None:
    """Return the module name for a path relative to the project root, if any.

    With ``root``, a source path that is itself a package is handled as in
    ``discover_modules``.
    """
    file = PurePosixPath(path)
    sources = tuple(source_paths)
    imports = _import_root_each(root, sources) if root is not None else list(sources)
    for source, import_root in zip(sources, imports, strict=True):
        source_root = PurePosixPath(source)
        if source_root != PurePosixPath(".") and not file.is_relative_to(source_root):
            continue
        if import_root == ".":
            return module_name(file)
        return module_name(file.relative_to(import_root))
    return None


# pytest's python_files for the project in hand: set from its configuration.
_test_file_patterns: tuple[str, ...] = ("test_*.py", "*_test.py")


def use_test_files(patterns: tuple[str, ...]) -> None:
    """Recognise test files by these patterns (pytest's ``python_files``) from now on."""
    global _test_file_patterns
    _test_file_patterns = tuple(patterns) or ("test_*.py", "*_test.py")


def is_test_file(path: PurePosixPath | Path) -> bool:
    """Whether pytest collects tests from this file (``python_files``).

    By default ``test_*.py`` and ``*_test.py``. As pytest matches: a pattern
    without a slash against the name, one with a slash against the end of the path.
    """
    return _is_test_path(PurePosixPath(path).as_posix())


def _is_test_path(posix: str) -> bool:
    name = posix.rsplit("/", 1)[-1]
    if not name.endswith(".py"):
        return False
    whole = "/" + posix.lstrip("/")
    for pattern in _test_file_patterns:
        if "/" in pattern:
            if fnmatch(whole, "*/" + pattern.lstrip("/")):
                return True
        elif fnmatch(name, pattern):
            return True
    return False


def discover_test_files(root: Path, test_paths: Iterable[str]) -> list[PurePosixPath]:
    """List test files under the test paths, relative to the project root."""
    test_paths = tuple(test_paths)
    found: list[PurePosixPath] = kept(
        ("tests", str(root), test_paths, _test_file_patterns),
        lambda: _discover_test_files(root, test_paths),
    )
    return list(found)


def _discover_test_files(root: Path, test_paths: tuple[str, ...]) -> list[PurePosixPath]:
    found: set[str] = set()
    absolute = Path(root).absolute().as_posix().rstrip("/")
    for test_path in test_paths:
        target = os.path.join(root, test_path)
        base = PurePosixPath(test_path).as_posix()
        if os.path.isfile(target):
            candidates = [base]
        else:
            candidates = [
                relative if base == "." else f"{base}/{relative}"
                for relative in _python_files_below(target)
            ]
        for relative in candidates:
            # pytest matches the whole path: patterns with a slash can reach above the root.
            if _is_test_path(f"{absolute}/{relative}"):
                found.add(relative)
    return [PurePosixPath(relative) for relative in sorted(found)]


def _python_files_below(directory: str) -> list[str]:
    """The ``.py`` files below ``directory``, relative to it, in name order.

    Hidden folders, build and environment folders and virtual environments
    are left out.
    """
    found: list[str] = []

    def walk(folder: str, prefix: str) -> None:
        try:
            with os.scandir(folder) as listing:
                entries = sorted(listing, key=lambda entry: os.path.normcase(entry.name))
        except OSError:
            return
        for entry in entries:
            name = entry.name
            try:
                is_dir = entry.is_dir()
            except OSError:
                is_dir = False
            if is_dir:
                if name.startswith(".") or name in SKIPPED_DIRS or name.endswith(".egg-info"):
                    continue
                if os.path.isfile(os.path.join(entry.path, "pyvenv.cfg")):
                    continue  # a virtual environment inside the project
                walk(entry.path, f"{prefix}{name}/")
            elif os.path.splitext(name)[1] == ".py":
                found.append(prefix + name)

    walk(directory, "")
    return found
