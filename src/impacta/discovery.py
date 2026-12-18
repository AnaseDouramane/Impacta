"""Find the Python modules and test files of a project."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath

_SKIPPED_DIRS = {"__pycache__", "node_modules", "site-packages", "build", "dist", "venv"}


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


def discover_modules(root: Path, source_paths: Iterable[str]) -> dict[str, Module]:
    """Map every importable module under the source paths to its file."""
    modules: dict[str, Module] = {}
    source_paths = tuple(source_paths)
    for source, import_root in zip(
        source_paths, _import_root_each(root, source_paths), strict=True
    ):
        source_root = root / source
        for file in _iter_python_files(source_root):
            name = module_name(PurePosixPath(file.relative_to(root / import_root).as_posix()))
            if name is None or name in modules:
                continue
            modules[name] = Module(
                name=name,
                path=PurePosixPath(file.relative_to(root).as_posix()),
                is_package=file.name == "__init__.py",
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
    name = path.name
    if not name.endswith(".py"):
        return False
    whole = "/" + PurePosixPath(path).as_posix().lstrip("/")
    for pattern in _test_file_patterns:
        if "/" in pattern:
            if fnmatch(whole, "*/" + pattern.lstrip("/")):
                return True
        elif fnmatch(name, pattern):
            return True
    return False


def discover_test_files(root: Path, test_paths: Iterable[str]) -> list[PurePosixPath]:
    """List test files under the test paths, relative to the project root."""
    found: set[PurePosixPath] = set()
    for test_path in test_paths:
        target = root / test_path
        if target.is_file():
            candidates: Iterable[Path] = [target]
        else:
            candidates = _iter_python_files(target)
        for file in candidates:
            if is_test_file(file):
                found.add(PurePosixPath(file.relative_to(root).as_posix()))
    return sorted(found)


def _iter_python_files(directory: Path) -> Iterator[Path]:
    if not directory.is_dir():
        return
    for entry in sorted(directory.iterdir()):
        if entry.is_dir():
            if entry.name.startswith(".") or entry.name in _SKIPPED_DIRS:
                continue
            if (entry / "pyvenv.cfg").is_file() or entry.name.endswith(".egg-info"):
                continue  # a virtual environment inside the project
            yield from _iter_python_files(entry)
        elif entry.suffix == ".py":
            yield entry
