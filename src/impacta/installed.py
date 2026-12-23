"""The project's code when the tests import an installed copy of it.

``pip install .`` (without ``-e``) copies the project into ``site-packages``, and
its tests then run that copy, not the files in the repository. What they ran has
to be told in terms of the repository's files, the ones that change:

- while tests run, the copies of the project's packages are found on ``sys.path``
  and measured too, and what is measured in a copy counts for its source file;
- a copy that is not the same as its source (installed before the last edit, or
  written differently by the build) is remembered with the map: line numbers mean
  nothing there, so a change on either side runs the whole suite;
- a copy that cannot be measured (compiled, or a package installed under another
  name) keeps the map from being recorded at all.
"""

from __future__ import annotations

import json
import os
import sys
import sysconfig
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

REPORT = "installed.json"  # one per process, next to the coverage data

# Folders that hold installed code wherever they are, inside the project too (.venv).
_INSTALL_DIRS = {"site-packages", "dist-packages"}
_SKIPPED = {"__pycache__", "node_modules", "venv", "build", "dist"}


@dataclass(frozen=True)
class Copy:
    """An installed package or module, and the source it was made from (absolute paths)."""

    installed: str
    source: str
    module: str = ""  # the dotted name, for a copy that is a single file


def find_copies(sources: Iterable[str], search_path: Sequence[str], root: Path) -> list[Copy]:
    """Copies of the packages in ``sources`` that ``search_path`` would import."""
    found: dict[str, Copy] = {}
    entries = _install_folders(search_path, root)
    for name in dict.fromkeys(sources):
        source = Path(name).resolve()
        if not source.is_dir():
            continue
        top, parts = source, list[str]()
        while (top / "__init__.py").is_file():  # a source path that is itself a package
            parts.insert(0, top.name)
            top = top.parent
        for entry in entries:
            if parts:
                pairs = iter([Copy(str(entry.joinpath(*parts)), str(source))])
            else:
                pairs = _matching(source, entry, ())
            for copy in pairs:
                if not Path(copy.installed).exists() or _same(copy.installed, copy.source):
                    continue  # not there, or a link to the source
                found.setdefault(copy.installed, copy)
    return list(found.values())


def _install_folders(search_path: Sequence[str], root: Path) -> list[Path]:
    """The folders of ``search_path`` that can hold a copy: not the project, not Python."""
    root = root.resolve()
    standard = {
        os.path.normcase(os.path.realpath(sysconfig.get_path(name)))
        for name in ("stdlib", "platstdlib")
    }
    folders: list[Path] = []
    for entry in dict.fromkeys(search_path):
        if not entry or not Path(entry).is_dir():
            continue
        folder = Path(os.path.normpath(Path(entry).absolute()))
        real = folder.resolve()
        if os.path.normcase(str(real)) in standard:
            continue
        if real.is_relative_to(root) and not _INSTALL_DIRS & set(real.parts):
            continue
        folders.append(folder)
    return folders


def _matching(source: Path, installed: Path, prefix: tuple[str, ...]) -> Iterator[Copy]:
    """The packages and modules of ``source`` that ``installed`` has too."""
    for child in sorted(source.iterdir()):
        name = child.name
        if name.startswith(".") or name in _SKIPPED:
            continue
        target = installed / name
        if name.endswith(".py"):
            if target.is_file() and child.is_file():
                yield Copy(str(target), str(child), ".".join((*prefix, name[:-3])))
        elif not target.is_dir() or not child.is_dir():
            continue
        elif (child / "__init__.py").is_file():
            yield Copy(str(target), str(child))
        else:  # a namespace package: other projects install into the same folder
            yield from _matching(child, target, (*prefix, name))


def _same(a: str, b: str) -> bool:
    try:
        return Path(a).samefile(b)
    except OSError:
        return False


class SourceFinder:
    """Tells which source file an installed file was copied from."""

    def __init__(self, copies: Iterable[Copy]) -> None:
        self.copies = list(copies)
        self._prefixes: list[tuple[str, int, Copy]] = []
        for copy in self.copies:
            for name in dict.fromkeys((copy.installed, os.path.realpath(copy.installed))):
                self._prefixes.append((os.path.normcase(name), len(name), copy))

    def __bool__(self) -> bool:
        return bool(self.copies)

    def find(self, path: str) -> tuple[Copy, str] | None:
        """The copy ``path`` belongs to, and the path of its source file."""
        name = os.path.normcase(path)
        for prefix, length, copy in self._prefixes:
            if name == prefix:
                return copy, copy.source
            if name.startswith(prefix) and name[length] == os.sep:
                return copy, copy.source + path[length:]
        return None


def unmeasured(finder: SourceFinder, root: Path) -> list[str]:
    """Modules of the project loaded from a copy whose lines cannot be measured.

    Compiled ones, ones reached through a link to somewhere else, and, when no
    loaded module could be told to be the project's, those its installed
    distribution says are (a package the build renames).
    """
    found: set[str] = set()
    known = False
    for file in _loaded_files():
        match = finder.find(file)
        if match is None:
            continue
        source = Path(match[1])
        if file.endswith(".py"):
            if source.is_file():
                known = True
                if finder.find(os.path.realpath(file)) is None:
                    found.add(file)
        elif source.with_name(f"{source.name.split('.', 1)[0]}.py").is_file():
            known = True
            found.add(file)
    if not known:
        found.update(_own_modules(root))
    return sorted(found)


def _loaded_files() -> list[str]:
    files = (getattr(module, "__file__", None) for module in list(sys.modules.values()))
    return [file for file in files if isinstance(file, str)]


def _own_modules(root: Path) -> list[str]:
    """Loaded modules that the project's own distribution, installed as a copy, holds."""
    from importlib import metadata

    from impacta.environment import project_name

    name = project_name(root)
    if not name:
        return []
    installed: set[str] = set()
    # All the distributions of that name: "pip install -e ." with setuptools also
    # leaves an egg-info in the project, which is found first and does not say
    # that the project is installed in place.
    for distribution in metadata.distributions(name=name):
        try:
            direct = json.loads(distribution.read_text("direct_url.json") or "{}")
            if direct.get("dir_info", {}).get("editable"):
                continue
            installed.update(
                _place(str(distribution.locate_file(file)))
                for file in distribution.files or ()
                if file.suffix == ".py"
            )
        except (OSError, ValueError, AttributeError):
            continue
    return [f for f in _loaded_files() if _place(f) in installed and not _in_source(f, root)]


def _in_source(file: str, root: Path) -> bool:
    """Whether a file is the project's own, not a copy in a virtualenv inside it."""
    real = Path(file).resolve()
    root = root.resolve()
    return real.is_relative_to(root) and not _INSTALL_DIRS & set(real.relative_to(root).parts)


def _place(file: str) -> str:
    return os.path.normcase(os.path.normpath(Path(file).absolute()))


def write_report(folder: Path, copies: Iterable[Copy], missed: Sequence[str] = ()) -> None:
    """Leave what this process found for whoever reads its coverage."""
    payload = {
        "copies": [[copy.installed, copy.source, copy.module] for copy in copies],
        "unmeasured": list(missed),
    }
    (folder / f"{REPORT}.{os.getpid()}").write_text(json.dumps(payload), encoding="utf-8")


def read_reports(folder: Path) -> tuple[list[Copy], list[str]]:
    """The copies, and the modules that could not be measured, of every process of a run."""
    copies: dict[Copy, None] = {}
    missed: set[str] = set()
    for part in sorted(folder.glob(f"{REPORT}.*")):
        try:
            raw = json.loads(part.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for installed, source, module in raw.get("copies", ()):
            copies[Copy(str(installed), str(source), str(module))] = None
        missed.update(str(name) for name in raw.get("unmeasured", ()))
    return list(copies), sorted(missed)


def differing(copies: Mapping[str, str], shas: Mapping[str, str]) -> dict[str, str]:
    """Project files whose installed copy has other content, with that content's hash.

    ``copies`` maps an installed package or module to its source, relative to
    the project; ``shas`` holds the project's files and their hashes. A file
    without a copy (left out of the package, or new) is not one of them.
    """
    from impacta.baseline import content_sha

    found: dict[str, str] = {}
    for installed, source in copies.items():
        for path, sha in shas.items():
            if path == source:
                file = Path(installed)
            elif path.startswith(f"{source}/"):
                file = Path(installed, path[len(source) + 1 :])
            else:
                continue
            try:
                copied = content_sha(file.read_bytes())
            except OSError:
                continue
            if copied != sha:
                found[path] = copied
    return found


@dataclass(frozen=True)
class InstalledCode:
    """The copies the map's tests ran, as the map remembers them."""

    copies: Mapping[str, str]  # installed path -> source path relative to the project
    differing: Mapping[str, str]  # source files whose copy differed -> hash of the copy

    def to_meta(self) -> dict[str, object]:
        return {"copies": dict(self.copies), "differing": dict(self.differing)}


def compare(
    recorded: InstalledCode, old: Mapping[str, str], new: Mapping[str, str]
) -> tuple[list[str], list[str]]:
    """What the installed copies say about a selection made from the map.

    ``old`` and ``new`` hold the hashes of the project's files in the map and
    now. First, the files that only the whole suite can answer for: their copy
    is neither what the map's tests ran nor the source as it is now. Second,
    the files edited since they were installed: tests would run the old code.
    """
    now = differing(recorded.copies, new)
    unknown: list[str] = []
    stale: list[str] = []
    for path in sorted({*now, *recorded.differing}):
        unchanged = old.get(path) == new.get(path)
        if path in recorded.differing:
            if not unchanged or now.get(path) != recorded.differing[path]:
                unknown.append(path)
        elif now[path] == old.get(path):
            stale.append(path)
        else:
            unknown.append(path)
    return unknown, stale
