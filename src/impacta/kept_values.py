"""Find the tests that use a value changed code made for another test."""

from __future__ import annotations

import ast
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from impacta.bindings import Untraceable
from impacta.calling import Called, Project, Source, Use, Uses, as_bits, functions
from impacta.discovery import Module
from impacta.graph import DependencyGraph
from impacta.import_time import ImportTimeTracer
from impacta.imports import ImportStatement, absolute_module
from impacta.keeping import (
    CALLS,
    FILE_READERS,
    MEMBER,
    PROGRAM_RUNNERS,
    PROGRAM_STARTERS,
    Keeper,
    values_of,
)
from impacta.outlines import Outline, OutlineCache
from impacta.parsing import parse
from impacta.store import CoverageMap, file_sha

Place = tuple[str, int]  # a function: its file, and the first line of its body


@dataclass
class _Kept:
    """A keeper of the project, with the tests that made it keep something, as bits."""

    source: Source
    keeper: Keeper
    makers: int

    @property
    def place(self) -> Place:
        return self.source.path, self.keeper.first


@dataclass
class KeptValues:
    """Follows changed code into the caches and globals that keep what it makes.

    Sets of tests are held as bits, one for each test of the map.
    """

    store: CoverageMap
    graph: Callable[[], DependencyGraph]
    modules: Mapping[str, Module]
    test_files: list[PurePosixPath]
    root: Path
    outlines: OutlineCache
    _tracer: ImportTimeTracer | None = None
    _hashes: dict[str, str] = field(default_factory=dict)
    _by_base: dict[str, list[str]] = field(default_factory=dict)
    _tests: list[str] = field(default_factory=list)
    _bit: dict[str, int] = field(default_factory=dict)
    _ran: dict[tuple[str, int], int] = field(default_factory=dict)
    _made_with: dict[str, dict[Keeper, Uses]] = field(default_factory=dict)
    # What the change alters: functions, with the tests that ran the changed lines;
    # keepers, and the globals they fill; the tests that read a changed file, and
    # those that started a program which may have.
    _changed: dict[Place, int] = field(default_factory=dict)
    _altered: set[Place] = field(default_factory=set)
    _altered_names: set[tuple[str, str]] = field(default_factory=set)
    _readers: int = 0
    _starters: int = 0

    def trace(
        self,
        lines: Mapping[str, set[int]],
        affected: Mapping[str, set[int]],
        readers: Collection[str],
        starters: Collection[str] = (),
    ) -> dict[str, list[str]]:
        """The tests that a kept value takes a change to.

        The value is made by changed ``lines``, by ``affected`` ones (the same
        as before, but they read something else now), from a changed file
        (``readers`` are the tests that read one), or by a program that may use
        changed files (``starters`` are the tests that ran one).
        """
        found: dict[str, list[str]] = {}
        outside = bool(readers or starters)
        if not outside and not any(lines.values()) and not any(affected.values()):
            return found
        self._tests = self.store.test_ids()
        self._bit = {nodeid: 1 << index for index, nodeid in enumerate(self._tests)}
        self._readers = self._as_tests(readers)
        self._starters = self._as_tests(starters) | self._readers
        sources = self._sources()
        starts = self._start(lines, affected, sources)
        if not self._changed and not outside:
            return found
        project = Project(sources)
        waiting = []
        for source, keepers in sources.items():
            for keeper in keepers:
                makers = self._running(source.path, keeper.stores)
                if makers:
                    waiting.append(_Kept(source, keeper, makers))
        touched = self._starters
        for tests in self._changed.values():
            touched |= tests
        # A value made with another kept value changes with it: go on while some do.
        while True:
            new = [
                kept
                for kept in waiting
                if kept.makers & touched and self._reaches(kept, starts, project)
            ]
            if not new:
                return found
            waiting = [kept for kept in waiting if not any(kept is other for other in new)]
            for kept in new:
                given = self._given(kept, project)
                if not given:
                    continue  # each test makes its own
                touched |= given
                self._altered.add(kept.place)
                self._altered_names |= {(kept.source.path, n) for n in kept.keeper.state}
                keeper = kept.keeper
                name = f"{keeper.owner}.{keeper.name}" if keeper.owner else keeper.name
                reason = f"is given what {name}() of {kept.source.path} keeps, made by changed code"
                for index, nodeid in enumerate(self._tests):
                    if given >> index & 1:
                        found.setdefault(nodeid, []).append(reason)

    def _start(
        self,
        lines: Mapping[str, set[int]],
        affected: Mapping[str, set[int]],
        sources: Iterable[Source],
    ) -> dict[Place, int]:
        """Note the functions holding changed lines; returns those lines, as bits."""
        starts: dict[Place, int] = {}
        for source in sources:
            changed = as_bits(lines.get(source.path, ()))
            read = as_bits(affected.get(source.path, ()))
            if not changed and not read:
                continue
            same = self._same_code(source) if changed else set()
            for part in source.summary.parts:
                inside = (read if part.first in same else read | changed) & part.bits
                tests = self._running(source.path, inside)
                if tests:
                    starts[source.path, part.first] = inside
                    self._changed[source.path, part.first] = tests
        return starts

    def _same_code(self, source: Source) -> set[int]:
        """The functions of a file that only moved, or are only laid out anew."""
        now = self._read_current(source.path)
        try:
            tree = parse(now) if now is not None else None
        except SyntaxError:
            tree = None
        if tree is None:
            return set()
        after = {(owner, node.name, ast.dump(node)) for node, owner in functions(tree)}
        return {
            node.body[0].lineno
            for node, owner in functions(parse(source.text))
            if (owner, node.name, ast.dump(node)) in after
        }

    def _reaches(self, kept: _Kept, starts: Mapping[Place, int], project: Project) -> bool:
        """Whether something altered goes into making a kept value.

        From what the value is made with to what that can call, and on: only
        what the tests that made the value ran, one step after the other.
        """
        own = starts.get(kept.place, 0) & kept.keeper.decides
        if own and self._running(kept.source.path, own) & kept.makers:
            return True
        seen: dict[tuple[str, int | str], int] = {}
        made_with = self._made_with.get(kept.source.path)
        if made_with is None:
            made_with = self._made_with[kept.source.path] = values_of(parse(kept.source.text))
        uses = made_with.get(kept.keeper, {})
        pending = [(kept.source, kept.keeper.owner, uses, kept.makers)]
        while pending:
            source, owner, uses, alive = pending.pop()
            for use, lines in uses.items():
                tests = alive & self._running(source.path, lines) if lines else alive
                if not tests:
                    continue
                if tests & self._readers and use.name in FILE_READERS:
                    return True
                if tests & self._starters and _starts_program(use, source, project):
                    return True
                for target in project.targets(use, source, owner):
                    if isinstance(target, Called):
                        place = (target.path, target.part.first)
                        if place in self._altered and place != kept.place:
                            return True
                        ran = tests & self._running(target.path, target.part.bits)
                        new = ran & ~seen.get(place, 0)
                        if not new:
                            continue
                        seen[place] = seen.get(place, 0) | new
                        if self._changed.get(place, 0) & new and place != kept.place:
                            return True
                        next_uses = target.source.uses(target.part)
                        pending.append((target.source, target.part.owner, next_uses, new))
                    else:
                        if (target.path, target.name) in self._altered_names:
                            return True
                        name = (target.path, target.name)
                        new = tests & ~seen.get(name, 0)
                        if new:
                            seen[name] = seen.get(name, 0) | new
                            given = target.source.loaded(target.name)
                            pending.append((target.source, target.owner, given, new))
        return False

    def _given(self, kept: _Kept, project: Project) -> int:
        """The tests that can be given a value made for another one."""
        source, keeper = kept.source, kept.keeper
        if keeper.kind == CALLS and keeper.owner is None:
            return self._as_tests(self._reading(source, {keeper.name}))
        if keeper.kind in (CALLS, MEMBER) and keeper.owner is not None:
            by_name = self._expand(self._trace().tests_reading(keeper.name))
            given = self._as_tests(by_name & self._reading(source, {keeper.owner}))
            return given if self._is_shared(kept, given, project) else 0
        given = self._running(source.path, keeper.bits)
        if not self._is_shared(kept, given, project):
            return 0
        if keeper.state:
            given |= self._as_tests(self._reading(source, set(keeper.state)))
        return given if keeper.many or keeper.state else given & ~kept.makers

    def _is_shared(self, kept: _Kept, given: int, project: Project) -> bool:
        """Whether tests can share the object that keeps the values, as far as one can tell.

        They can when it is made on import, or when a test uses one it did not make.
        """
        owner = kept.keeper.owner
        if owner is None or not kept.keeper.in_object:
            return True
        makers = project.makers(owner)
        if not makers:
            return True
        made = 0
        for called in makers:
            made |= self._running(called.path, called.part.bits)
            on_import = as_bits(self.store.import_time_lines(called.path))
            if on_import & called.part.bits:
                return True
        return bool(given & ~made)

    def _running(self, path: str, lines: int) -> int:
        """The tests that ran one of some lines of a file."""
        key = (path, lines)
        known = self._ran.get(key)
        if known is None:
            known = 0
            for ran, tests in self.store.line_sets(path):
                if ran & lines:
                    for nodeid in tests:
                        known |= self._bit[nodeid]
            self._ran[key] = known
        return known

    def _as_tests(self, nodeids: Iterable[str]) -> int:
        found = 0
        for nodeid in nodeids:
            found |= self._bit.get(nodeid, 0)
        return found

    def _reading(self, source: Source, names: set[str]) -> set[str]:
        """The tests that read ``names`` of a file, through any import of it."""
        try:
            return self._expand(self._trace().trace_names(source.module, names).tests)
        except Untraceable:
            return set(self.store.test_ids())

    def _expand(self, tests: Iterable[str]) -> set[str]:
        """Test files and functions as the cases the map knows; what it does not know is new."""
        if not self._by_base:
            for nodeid in self.store.test_ids():
                for base in {nodeid, nodeid.split("[", 1)[0], nodeid.split("::", 1)[0]}:
                    self._by_base.setdefault(base, []).append(nodeid)
        return {nodeid for test in tests for nodeid in self._by_base.get(test, ())}

    def _sources(self) -> dict[Source, tuple[Keeper, ...]]:
        """Every file of the project and of its tests, as the map knows them, and its keepers."""
        paths = {str(module.path): name for name, module in self.modules.items()}
        for file in self.test_files:
            parts = file.parent.parts if file.name == "__init__.py" else file.with_suffix("").parts
            paths.setdefault(str(file), ".".join(parts))
        found = {}
        for path, module in paths.items():
            text = self._read_source(path)
            outline = self.outlines.get(text) if text is not None else None
            if text is not None and outline is not None:
                imports, stars = _imported(outline, module, path)
                source = Source(path, module, text, outline.summary, imports, stars)
                found[source] = outline.keepers
        return found

    def _trace(self) -> ImportTimeTracer:
        if self._tracer is None:
            self._tracer = ImportTimeTracer(
                graph=self.graph(),
                store=self.store,
                read_source=self._read_source,
                read_current=self._read_current,
                test_files=self.test_files,
                outlines=self.outlines,
            )
        return self._tracer

    def _read_current(self, path: str) -> str | None:
        try:
            return (self.root / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None

    def _read_source(self, path: str) -> str | None:
        """A file as it was when the map was made, whose lines the map counts."""
        if not self._hashes:
            self._hashes = self.store.file_hashes()
        file = self.root / path
        if file.is_file() and self._hashes.get(path) == file_sha(file):
            return self._read_current(path)
        return self.store.baseline_text(path)


def _starts_program(use: Use, source: Source, project: Project) -> bool:
    """Whether a use is a call that starts a program; ``Popen`` in a type is not."""
    if use.name != "__call__":
        return False
    module, original = source.imports.get(use.root, ("", ""))
    name = original if use.direct and original else use.holder
    if name in PROGRAM_STARTERS:
        return True
    return name in PROGRAM_RUNNERS and bool(module) and not project.has(module)


def _imported(
    outline: Outline, module: str, path: str
) -> tuple[dict[str, tuple[str, str]], list[str]]:
    """What a file calls the modules and the names it imports (see ``Source``)."""
    found: dict[str, tuple[str, str]] = {}
    stars = []
    for base, level, names in outline.imports:
        for name, alias in names:
            if base is None:  # import a.b, import a.b as c
                found[alias or name.split(".")[0]] = (name if alias else name.split(".")[0], "")
                continue
            statement = ImportStatement(module=base, names=(name,), level=level)
            package = path.endswith("/__init__.py")
            origin = absolute_module(statement, module, is_package=package) or module
            if name == "*":
                stars.append(origin)
            else:
                found[alias] = (origin, name)
    return found, stars
