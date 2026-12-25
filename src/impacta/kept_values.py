"""Find the tests that use a value changed code made for another test."""

from __future__ import annotations

import ast
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from impacta.bindings import Untraceable
from impacta.calling import (
    Called,
    Project,
    Read,
    Source,
    Target,
    Use,
    Uses,
    as_bits,
    bits,
    functions,
)
from impacta.discovery import Module
from impacta.graph import DependencyGraph
from impacta.import_time import ImportTimeTracer, TracedChange
from impacta.imports import ImportStatement, absolute_module
from impacta.keeping import (
    CALLS,
    FILE_FINDERS,
    FILE_READERS,
    LACKING,
    MEMBER,
    PROGRAM_RUNNERS,
    PROGRAM_STARTERS,
    STATE,
    Keeper,
    made_with,
)
from impacta.outlines import Outline, OutlineCache
from impacta.parsing import parse
from impacta.store import CoverageMap, file_sha

Place = tuple[str, int]  # a function: its file, and the first line of its body


# Up to so many tests, the map is asked what those ran, not what every test did.
_FEW = 1000
# A value that tests share is made by the first of each run that asks for it: by a few.
# When more did, most of them must get to the change for it to go into the value.
_HANDFUL = 10
# Unless it is near: so many calls away at most, each to a function the code names.
_NEAR = 3


@dataclass(eq=False)
class _Kept:
    """A keeper of the project, and the file it is in."""

    source: Source
    keeper: Keeper
    makers: int  # how many tests made the value

    @property
    def place(self) -> Place:
        return self.source.path, self.keeper.first

    @property
    def is_made_often(self) -> bool:
        return self.makers > _HANDFUL

    def made_by_most(self, tests: int) -> bool:
        """Whether what ``tests`` ran can go into the value, though others made it too."""
        return not self.is_made_often or 2 * tests.bit_count() >= self.makers


class _Runs:
    """The tests that ran some lines: all those of the map, or ``among`` some."""

    def __init__(self, store: CoverageMap, tests: _Tests, among: list[str] | None = None) -> None:
        self._store = store
        self._tests = tests
        self._among = among
        self._groups: dict[tuple[str, int], list[tuple[int, int]]] = {}
        self._known: dict[tuple[str, int], int] = {}

    def running(self, path: str, lines: int, body: int = 0) -> int:
        """The tests that ran one of some lines of a file, all in the ``body`` of a function."""
        key = path, lines
        known = self._known.get(key)
        if known is None:
            known = 0
            for ran, tests in self._grouped(path, body) if body else self._read(path):
                if ran & lines:
                    known |= tests
            self._known[key] = known
        return known

    def _read(self, path: str) -> list[tuple[int, int]]:
        """The sets of lines of a file that tests ran, each with those tests."""
        groups = self._groups.get((path, 0))
        if groups is None:
            groups = self._groups[path, 0] = [
                (ran, self._tests.as_bits(tests))
                for ran, tests in self._store.line_sets(path, self._among)
            ]
        return groups

    def _grouped(self, path: str, body: int) -> list[tuple[int, int]]:
        """The same for one function, where few sets differ."""
        groups = self._groups.get((path, body))
        if groups is None:
            merged: dict[int, int] = {}
            for ran, tests in self._read(path):
                if inside := ran & body:
                    merged[inside] = merged.get(inside, 0) | tests
            groups = self._groups[path, body] = list(merged.items())
        return groups


class _Tests:
    """The tests of the map, to hold sets of them as bits."""

    def __init__(self, nodeids: list[str]) -> None:
        self._nodeids = nodeids
        self._index = {nodeid: index for index, nodeid in enumerate(nodeids)}
        self._size = len(nodeids) // 8 + 1
        self.all = (1 << len(nodeids)) - 1

    def as_bits(self, nodeids: Iterable[str]) -> int:
        found = bytearray(self._size)
        for nodeid in nodeids:
            index = self._index.get(nodeid)
            if index is not None:
                found[index >> 3] |= 1 << (index & 7)
        return int.from_bytes(found, "little")

    def named(self, tests: int) -> list[str]:
        return [
            self._nodeids[start * 8 + place]
            for start, eight in enumerate(tests.to_bytes(self._size, "little"))
            if eight
            for place in range(8)
            if eight >> place & 1
        ]


@dataclass
class _Step:
    """A function, a name or a kept value that a search goes through."""

    tests: int  # those that can get to it, as bits
    reached: int = 0  # those that get to something altered from it
    before: list[tuple[_Step, int]] = field(default_factory=list)  # with the tests coming from each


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
    _readers_of: dict[tuple[str, frozenset[str]], int] = field(default_factory=dict)
    _tests: _Tests = field(init=False)
    _runs: _Runs = field(init=False)
    # What the change alters: functions, with the tests that ran the changed lines;
    # keepers, and the globals they fill; the tests that read a changed file, and
    # those that started a program which may have.
    _changed: dict[Place, int] = field(default_factory=dict)
    _altered: set[Place] = field(default_factory=set)
    _cached: set[Place] = field(default_factory=set)  # functions that do not run each time
    _altered_names: set[tuple[str, str]] = field(default_factory=set)
    _readers: int = 0
    _finders: int = 0  # those of the readers for whom a file came or went
    _starters: int = 0

    def trace(
        self,
        lines: Mapping[str, set[int]],
        affected: Mapping[str, set[int]],
        readers: Collection[str],
        starters: Collection[str] = (),
        chosen: Collection[str] = (),
        finders: Collection[str] = (),
    ) -> dict[str, str]:
        """The tests that a kept value takes a change to, with why, beside those ``chosen``.

        The value is made by changed ``lines``, by ``affected`` ones (the same
        as before, but they read something else now), from a changed file
        (``readers`` are the tests that read one, ``finders`` those of them that
        looked where one came or went), or by a program that may use changed files
        (``starters`` are the tests that ran one).
        """
        found: dict[str, str] = {}
        outside = bool(readers or starters)
        if not outside and not any(lines.values()) and not any(affected.values()):
            return found
        self._tests = _Tests(self.store.test_ids())
        self._runs = _Runs(self.store, self._tests)
        left = self._tests.all & ~self._tests.as_bits(self._expand(chosen))
        if not left:
            return found
        self._readers = self._tests.as_bits(readers)
        self._finders = self._tests.as_bits(finders)
        self._starters = self._tests.as_bits(starters) | self._readers
        sources = self._sources()
        starts = self._start(lines, affected, sources)
        if not self._changed and not outside:
            return found
        project = Project(sources)
        waiting = self._waiting(sources, project)
        touched = self._starters
        for tests in self._changed.values():
            touched |= tests
        # A value made with another kept value changes with it: go on while some do.
        while left:
            new = self._reached(waiting, starts, touched, project)
            if not new:
                break
            waiting = [kept for kept in waiting if kept not in new]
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
                found |= dict.fromkeys(self._tests.named(given & left), reason)
                left &= ~given
                if not left:
                    break
        return found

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
            same = self._same_code(source, changed) if changed else set()
            for part in source.summary.parts:
                inside = (read if part.first in same else read | changed) & part.bits
                tests = self._runs.running(source.path, inside)
                if tests:
                    starts[source.path, part.first] = inside
                    self._changed[source.path, part.first] = tests
        return starts

    def _same_code(self, source: Source, changed: int) -> set[int]:
        """The functions holding changed lines that only moved, or are only laid out anew."""
        now = self._read_current(source.path)
        try:
            tree = parse(now) if now is not None else None
        except SyntaxError:
            tree = None
        if tree is None:
            return set()
        before = [
            (owner, node)
            for node, owner in functions(parse(source.text))
            if changed & bits(node.body[0].lineno, node.end_lineno or node.body[0].lineno)
        ]
        names = {(owner, node.name) for owner, node in before}
        after = {
            (owner, node.name, ast.dump(node))
            for node, owner in functions(tree)
            if (owner, node.name) in names
        }
        return {
            node.body[0].lineno
            for owner, node in before
            if (owner, node.name, ast.dump(node)) in after
        }

    def _waiting(
        self, sources: Mapping[Source, tuple[Keeper, ...]], project: Project
    ) -> list[_Kept]:
        """The keepers of values that tests can share, and that some made."""
        waiting = []
        for source, keepers in sources.items():
            counts = self.store.line_counts(source.path) if keepers else []
            for keeper in keepers:
                if keeper.kind != STATE:
                    self._cached.add((source.path, keeper.first))
                if keeper.state and all(_is_module(name, source, project) for name in keeper.state):
                    continue  # event.remove(...) calls a function, and fills nothing
                makers = sum(tests for ran, tests in counts if ran & keeper.stores)
                if makers:
                    waiting.append(_Kept(source, keeper, makers))
        return waiting

    def _reached(
        self,
        waiting: Iterable[_Kept],
        starts: Mapping[Place, int],
        touched: int,
        project: Project,
    ) -> list[_Kept]:
        """The kept values that something altered goes into the making of.

        From what each value is made with to what that can call, and on: only
        what the tests that made the value ran, one step after the other, and
        only the ``touched`` tests, as no other gets to anything altered. The
        steps are shared: a large project has hundreds of values made with
        the same functions.
        """
        found = []
        runs = self._among(touched)
        searched: list[tuple[_Kept, _Step]] = []
        makers = 0
        for kept in waiting:
            path, keeper = kept.source.path, kept.keeper
            tests = touched & runs.running(path, keeper.stores)
            if not tests:
                continue
            # The objects that many tests fill are their own, unless some made none.
            many = keeper.in_object and kept.is_made_often
            if many and not tests & ~self._making(keeper, runs, project):
                continue
            own = starts.get(kept.place, 0) & keeper.decides
            made = own and runs.running(path, own) & tests
            if made or not kept.made_by_most(tests):
                if made or self._is_near(kept, tests, runs, project):
                    found.append(kept)
                continue
            searched.append((kept, _Step(tests)))
            makers |= tests
        runs = self._among(makers)
        steps: dict[tuple[str, int | str], _Step] = {}
        pending: list[tuple[_Step, Source, str | None, Uses, int]] = []
        for kept, step in searched:
            uses = made_with(parse(kept.source.text), kept.keeper)
            pending.append((step, kept.source, kept.keeper.owner, uses, kept.keeper.bits))
        while pending:
            step, source, owner, uses, body = pending.pop()
            for use, lines in uses.items():
                tests = step.tests
                if lines:
                    tests &= runs.running(source.path, lines, body)
                if not tests:
                    continue
                if use.name in FILE_READERS:
                    step.reached |= tests & self._readers
                elif use.name in FILE_FINDERS:
                    step.reached |= tests & self._finders
                if tests & self._starters and _starts_program(use, source, project):
                    step.reached |= tests & self._starters
                for target in self._targets(use, lines, source, owner, body, runs, project):
                    place = target.part.first if isinstance(target, Called) else target.name
                    following = steps.get((target.path, place))
                    if following is None:
                        following = self._step(target, makers, runs)
                        steps[target.path, place] = following
                        if following.reached != following.tests:
                            pending.append(_inside(target, following))
                    if following.tests & tests:
                        following.before.append((step, tests))
        grown = [step for step in (*steps.values(), *(s for _, s in searched)) if step.reached]
        while grown:
            step = grown.pop()
            for earlier, tests in step.before:
                more = step.reached & tests & ~earlier.reached
                if more:
                    earlier.reached |= more
                    grown.append(earlier)
        for kept, step in searched:
            if step.reached and (
                kept.made_by_most(step.reached) or self._is_near(kept, step.reached, runs, project)
            ):
                found.append(kept)
        return found

    def _is_near(self, kept: _Kept, tests: int, runs: _Runs, project: Project) -> bool:
        """Whether something altered goes into a value in a few calls, all sure."""
        source, keeper = kept.source, kept.keeper
        uses = made_with(parse(source.text), keeper)
        following = [(_Step(tests), source, keeper.owner, uses, keeper.bits)]
        for _ in range(_NEAR):
            current, following = following, []
            for step, inside, owner, used, body in current:
                for use, lines in used.items():
                    ran = step.tests & (runs.running(inside.path, lines, body) if lines else -1)
                    targets, sure = project.targets(use, inside, owner) if ran else ((), False)
                    for target in targets if sure else ():
                        after = self._step(target, ran, runs)
                        if after.reached:
                            return True
                        if after.tests:
                            following.append(_inside(target, after))
        return False

    def _targets(
        self,
        use: Use,
        lines: int,
        source: Source,
        owner: str | None,
        body: int,
        runs: _Runs,
        project: Project,
    ) -> tuple[Target, ...]:
        """What a use leads to; a guess counts when most tests that ran the use ran that too."""
        targets, sure = project.targets(use, source, owner)
        if sure or not lines or not targets:
            return targets
        ran = 0
        for target in targets:
            # A cached function runs for one test, and others call it too.
            if isinstance(target, Read) or (target.path, target.part.first) in self._cached:
                return targets
            ran |= runs.running(target.path, target.part.bits, target.part.bits)
        using = runs.running(source.path, lines, body)
        return targets if 2 * (using & ran).bit_count() >= using.bit_count() else ()

    def _among(self, tests: int) -> _Runs:
        """What ran some tests: asked of the map for them alone when they are few."""
        if tests.bit_count() > _FEW:
            return self._runs
        return _Runs(self.store, self._tests, self._tests.named(tests))

    def _step(self, target: Target, makers: int, runs: _Runs) -> _Step:
        if isinstance(target, Read):
            altered = (target.path, target.name) in self._altered_names
            return _Step(makers, makers if altered else 0)
        place = target.path, target.part.first
        if place in self._altered:
            return _Step(makers, makers)
        tests = makers & runs.running(target.path, target.part.bits, target.part.bits)
        return _Step(tests, tests & self._changed.get(place, 0))

    def _making(self, keeper: Keeper, runs: _Runs, project: Project) -> int:
        """The tests that made an object of the class a keeper is in."""
        made = 0
        for called in project.makers(keeper.owner) if keeper.owner is not None else ():
            made |= runs.running(called.path, called.part.bits, called.part.bits)
        return made

    def _given(self, kept: _Kept, project: Project) -> int:
        """The tests that can be given a value made for another one."""
        source, keeper = kept.source, kept.keeper
        others = self._tests.all
        if keeper.kind == LACKING and keeper.owner is not None:
            # Reading what is there runs no code of the class: whoever reads the object
            # may have been given it, but for a test that made one and filled it.
            filled = self._runs.running(source.path, keeper.stores)
            others &= ~(filled & self._making(keeper, self._runs, project))
            return others & self._reading(source, {keeper.owner})
        if keeper.in_object:
            # A test that makes such an object is taken to use its own, unless it
            # asked for the value and never filled it: that one was in the object.
            path, asked = source.path, keeper.decides & ~keeper.stores
            filled = self._runs.running(path, keeper.stores)
            others &= ~self._making(keeper, self._runs, project) | (
                self._runs.running(path, asked) & ~filled if asked else 0
            )
        if keeper.kind == CALLS and keeper.owner is None:
            return self._reading(source, {keeper.name})
        if keeper.kind in (CALLS, MEMBER) and keeper.owner is not None:
            # Asked first of more tests than there are: who reads the class takes long to tell.
            # A getattr(...) of any name would make a reader of most tests: it counts
            # when some code says this name in a string.
            trace = self._trace()
            given = others and others & self._of(
                trace.readers_of(keeper.name, spelled=not trace.is_said(keeper.name))
            )
            return given and given & self._reading(source, {keeper.owner})
        given = others & self._runs.running(source.path, keeper.bits)
        if keeper.state:
            given |= self._reading(source, set(keeper.state))
        if not keeper.many and not keeper.state:
            given &= ~self._runs.running(source.path, keeper.stores)
        return given

    def _reading(self, source: Source, names: set[str]) -> int:
        """The tests that read ``names`` of a file, through any import of it."""
        key = source.module, frozenset(names)
        known = self._readers_of.get(key)
        if known is None:
            try:
                known = self._of(self._trace().trace_names(source.module, names, running=False))
            except Untraceable:
                known = self._tests.all
            self._readers_of[key] = known
        return known

    def _of(self, traced: TracedChange) -> int:
        """The tests that read something, or ran a line that does."""
        found = self._tests.as_bits(self._expand(traced.tests))
        for path, lines in traced.lines.items():
            found |= self._runs.running(path, as_bits(lines))
        return found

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


def _inside(target: Target, step: _Step) -> tuple[_Step, Source, str | None, Uses, int]:
    """What a target uses, and the lines it is in."""
    source = target.source
    if isinstance(target, Read):
        return step, source, target.owner, source.loaded(target.name), 0
    return step, source, target.part.owner, source.uses(target.part), target.part.bits


def _is_module(name: str, source: Source, project: Project) -> bool:
    module, original = source.imports.get(name, ("", ""))
    return bool(module) and (not original or project.has(f"{module}.{original}"))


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
