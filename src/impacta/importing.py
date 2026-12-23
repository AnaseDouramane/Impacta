"""Code a test depends on because it ran while a module it uses was imported.

A test file that says ``@app.get("/items")`` at module level runs the library's
routing code once, when it is imported and before any test: a change there can
fail every test of the file, though none of them runs it. The same goes for a
helper module (``tests/main.py``) or an example application the tests import: it
runs once, for whoever imports it first, and everyone else finds it loaded.

While a run is measured, the lines a module runs on import are recorded under a
context naming the module, together with who loaded what. Afterwards each test
gets the lines of every module it depends on, through the imports between them.
Lines a library module runs on import *within its own package* are left out:
every test would get them, and ``impacta.import_time`` follows those by name.
"""

from __future__ import annotations

import json
import os
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from coverage.numbits import numbits_union

from impacta.config import Config
from impacta.discovery import is_test_file
from impacta.graph import resolve_import
from impacta.imports import ImportStatement, parse_file

# Coverage context of a module's import. Node ids never start with "@".
IMPORT_CONTEXT = "@import:"
REPORT = "imported.json"
CONFTEST = "conftest.py"
PACKAGE = "__init__.py"


@dataclass
class ImportReport:
    """The project's modules a run imported, by path, and what loaded them.

    ``loads`` maps a coverage context (a test, a wider fixture, the import of
    another module, or "" for pytest itself) to the modules first imported, or
    asked for by a name built at run time, while it was the current one.
    ``touched`` holds the project files each module read on import, and the
    folders it listed (see ``impacta.touches``).
    """

    names: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    loads: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    touched: dict[str, dict[str, set[str]]] = field(default_factory=lambda: defaultdict(dict))

    def write(self, folder: Path) -> None:
        payload = {
            "names": {path: sorted(names) for path, names in self.names.items()},
            "loads": {context: sorted(paths) for context, paths in self.loads.items()},
            "touched": {
                module: {kind: sorted(paths) for kind, paths in touched.items()}
                for module, touched in self.touched.items()
            },
        }
        (folder / f"{REPORT}.{os.getpid()}").write_text(json.dumps(payload), encoding="utf-8")

    @classmethod
    def read(cls, folder: Path) -> ImportReport:
        """What every process of a run left in ``folder``."""
        report = cls()
        for part in sorted(folder.glob(f"{REPORT}.*")):
            try:
                raw = json.loads(part.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for path, names in raw.get("names", {}).items():
                report.names[path].update(names)
            for context, paths in raw.get("loads", {}).items():
                report.loads[context].update(paths)
            for module, touched in raw.get("touched", {}).items():
                for kind, paths in touched.items():
                    report.touched[module].setdefault(kind, set()).update(paths)
        return report


@dataclass(frozen=True)
class Layout:
    """Where the project keeps its code and its tests, relative to its root."""

    sources: tuple[str, ...] = (".",)
    tests: tuple[str, ...] = ()

    @classmethod
    def of(cls, config: Config) -> Layout:
        return cls(sources=tuple(config.source_paths), tests=tuple(config.test_paths))

    def package(self, path: str) -> str | None:
        """The top-level package or module of a source file; None for any other file.

        Test code is never a package's own, even kept inside it.
        """
        file = PurePosixPath(path)
        if is_test_file(file) or file.name == CONFTEST:
            return None
        if any(file.is_relative_to(d) for d in self.tests if d not in ("", ".")):
            return None
        inside = [s for s in self.sources if s in ("", ".") or file.is_relative_to(s)]
        if not inside:
            return None
        source = max(inside, key=len)
        parts = file.parts if source in ("", ".") else file.relative_to(source).parts
        return f"{source}/{parts[0]}" if parts else source


class ImportedCode:
    """The lines each test gets from the modules it depends on."""

    def __init__(
        self,
        root: Path,
        report: ImportReport,
        ran: Mapping[str, Mapping[str, bytes]],
        layout: Layout,
        *,
        packages: Iterable[str] = (),
        parse: Callable[[Path], Sequence[ImportStatement]] = parse_file,
    ) -> None:
        self.root = root
        self.report = report
        self.ran = ran  # module -> project file -> the lines its import ran there
        self.parse = parse
        # Source folders that are a package themselves (source-paths = ["fastapi"]).
        self.whole = tuple(f"{p}/" for p in packages)
        self.layout = layout
        self.paths = {name: path for path, names in report.names.items() for name in names}
        self._foreign: dict[str, dict[str, bytes]] = {}
        self._edges: dict[str, set[str]] = {}
        self._reached: dict[frozenset[str], dict[str, tuple[bytes, ...]]] = {}
        # What pytest itself loaded (a plugin module) serves every test. A test
        # file, a conftest.py or a package only serves the tests it holds.
        self.contexts = [c for c in report.loads if c and not c.startswith(IMPORT_CONTEXT)]
        self.everywhere = {
            path
            for path in report.loads.get("", ())
            if not is_test_file(PurePosixPath(path))
            and PurePosixPath(path).name not in (CONFTEST, PACKAGE)
        }

    def own(self) -> dict[str, bytes]:
        """The lines packages ran on their own import, which no test in particular gets.

        All of them when the run left no report: then nobody can be given any.
        """
        found: dict[str, bytes] = {}
        for module, files in self.ran.items():
            elsewhere = self._from_elsewhere(module) if self.report.names else {}
            for file, bits in files.items():
                if file not in elsewhere:
                    found[file] = numbits_union(found.get(file, b""), bits)
        return found

    def for_test(self, nodeid: str, fixtures: Iterable[str]) -> Mapping[str, tuple[bytes, ...]]:
        """Project files with the line sets ``nodeid`` gets; ``fixtures`` are contexts it uses."""
        if not self.ran:
            return {}
        file = PurePosixPath(nodeid.split("::", 1)[0])
        start = {str(file), *self.everywhere}
        for folder in file.parents:
            start.update((str(folder / CONFTEST), str(folder / PACKAGE)))
        loaded: set[str] = set()
        for context in (nodeid, *fixtures):
            loaded |= self.report.loads.get(context, set())
        start |= loaded
        key = frozenset(path for path in start if path in self.report.names)
        if key not in self._reached:
            self._reached[key] = self._lines(key)
        return self._reached[key]

    def first_loaded(self, context: str) -> set[str]:
        """The modules whose import ran inside ``context``, those they loaded included."""
        found: set[str] = set()
        pending = list(self.report.loads.get(context, ()))
        while pending:
            path = pending.pop()
            if path not in found:
                found.add(path)
                pending.extend(self.report.loads.get(IMPORT_CONTEXT + path, ()))
        return found

    def _lines(self, start: Iterable[str]) -> dict[str, tuple[bytes, ...]]:
        lines: dict[str, set[bytes]] = defaultdict(set)
        seen: set[str] = set()
        pending = list(start)
        while pending:
            path = pending.pop()
            if path in seen:
                continue
            seen.add(path)
            for file, bits in self._from_elsewhere(path).items():
                lines[file].add(bits)
            pending.extend(self._imports(path) - seen)
        return {file: tuple(sorted(found)) for file, found in lines.items()}

    def _from_elsewhere(self, module: str) -> dict[str, bytes]:
        """The lines a module's import ran outside its own package."""
        known = self._foreign.get(module)
        if known is None:
            own = self._package(module)
            known = self._foreign[module] = {
                file: bits
                for file, bits in self.ran.get(module, {}).items()
                if file != module and (own is None or self._package(file) != own)
            }
        return known

    def _package(self, path: str) -> str | None:
        package = self.layout.package(path)
        if package is None:
            return None
        return next((folder for folder in self.whole if path.startswith(folder)), package)

    def _imports(self, path: str) -> set[str]:
        """The modules one module depends on: in its code, by name, and its packages."""
        known = self._edges.get(path)
        if known is not None:
            return known
        found = set(self.report.loads.get(IMPORT_CONTEXT + path, ()))
        names = self.report.names.get(path, set())
        is_package = PurePosixPath(path).name == PACKAGE
        targets: set[str] = set()
        statements = self.parse(self.root / path)
        for name in names:
            for statement in statements:
                targets |= resolve_import(statement, name, self.paths, is_package=is_package)
            targets.add(name)
        for target in targets:
            # Importing a.b.c runs a and a.b first.
            parts = target.split(".")
            found.update(
                self.paths[parent]
                for parent in (".".join(parts[:n]) for n in range(1, len(parts) + 1))
                if parent in self.paths
            )
        found.discard(path)
        self._edges[path] = found
        return found
