"""Select tests for changes to code that runs at import time, by following bindings.

The coverage map cannot attribute import-time code to tests. The import graph
can, but at file level: every test that imports the module, which in a package
that re-exports its API from ``__init__`` is every test. This follows instead
what the change rebinds, and who reads it:

- the changed module's own functions that read a rebound name;
- in every module that imports one of those names (``from m import LIMIT``), or
  reads it from the module (``m.LIMIT``), or re-exports it, the same, in turn;
- a changed class member, through its class: instances and subclasses are made by
  code that names the class;
- functions whose decorators or signature changed;
- module-level code that reads a rebound name rebinds names of its own, which
  are followed the same way;
- test files that read a rebound name: the tests that read it, or the whole
  file when module-level code or a fixture does.

Readers are mapped to tests through the coverage map: the tests that ran their
body. Anything bindings cannot describe raises ``Untraceable``, and the caller
keeps the import graph's answer.
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import cast

from impacta.bindings import (
    ALL,
    Bindings,
    Matcher,
    ModuleUse,
    Reader,
    Untraceable,
    _is_docstring,
    bound_names,
    changed_bindings,
    compare,
    exported_names,
    uses,
)
from impacta.discovery import is_test_file
from impacta.graph import DependencyGraph
from impacta.imports import ImportStatement, absolute_module, pytest_plugins
from impacta.outlines import Outline, OutlineCache, outline_of
from impacta.parsing import parse
from impacta.registering import Registering, Tables
from impacta.rules import is_in_scope
from impacta.store import CoverageMap
from impacta.test_changes import is_test_class

SourceReader = Callable[[str], str | None]
MAX_ROUNDS = 20


@dataclass
class TracedChange:
    """Tests that can observe a change made at import time, with why."""

    tests: dict[str, list[str]] = field(default_factory=dict)
    names: set[str] = field(default_factory=set)
    # Folders whose every test a pytest hook reading a changed name can affect.
    everywhere: set[PurePosixPath] = field(default_factory=set)
    # The lines inside the library's functions that read a changed name, by file.
    lines: dict[str, set[int]] = field(default_factory=dict)

    def add(self, nodeid: str, reason: str) -> None:
        reasons = self.tests.setdefault(nodeid, [])
        if reason not in reasons:
            reasons.append(reason)


@dataclass
class _State:
    """Rebound names per module, and class members rebound anywhere."""

    names: dict[str, set[str]] = field(default_factory=dict)
    attributes: set[str] = field(default_factory=set)
    # The rebound names of every module under each top-level package (`import pkg`).
    _tops: dict[str, set[str]] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        for module, names in self.names.items():
            self._tops.setdefault(module.split(".")[0], set()).update(names)

    def add(self, module: str, names: Iterable[str]) -> None:
        """Count ``names`` as rebound in ``module``."""
        own = self.names.setdefault(module, set())
        new = set(names) - own
        if new:
            own |= new
            self._tops.setdefault(module.split(".")[0], set()).update(new)

    def under(self, top: str) -> set[str]:
        """Names rebound in ``top`` or any module inside it."""
        return self._tops.get(top, set())

    def size(self) -> int:
        return sum(len(n) for n in self.names.values()) + len(self.attributes)


@dataclass
class ImportTimeTracer:
    """Follows import-time changes through the modules and test files of a project."""

    graph: DependencyGraph
    store: CoverageMap
    read_source: SourceReader  # a file's content at the map's commit
    read_current: SourceReader  # a file's content in the working tree
    test_files: list[PurePosixPath]  # every Python file under the test paths
    _trees: dict[tuple[str, bool], ast.Module | None] = field(default_factory=dict)
    # uses() of a file with a matcher, worked out once: every changed file and
    # every round of following names asks again, mostly with the same matcher.
    _uses: dict[tuple[object, ...], ModuleUse | Untraceable] = field(default_factory=dict)
    _dotted: dict[PurePosixPath, str] = field(default_factory=dict)
    # Outlines kept on disk by content: a file is parsed only when it may read
    # a changed binding. None works each one out from the parsed file.
    outlines: OutlineCache | None = None
    _outlined: dict[tuple[str, bool], Outline | None] = field(default_factory=dict)
    _registering: Registering | None = None

    def trace(
        self,
        path: str,
        module: str,
        old: tuple[str, set[int]],
        new: tuple[str, set[int]] | None,
    ) -> TracedChange:
        """Tests for the import-time changes of one file.

        ``old`` is the file at the map's commit with the changed lines in its
        numbering; ``new`` the file as it is now, with its changed lines.
        """
        if new is None:
            bindings = compare(changed_bindings(*old), Bindings())
        else:
            bindings = compare(
                changed_bindings(*old, other=new[0]), changed_bindings(*new, other=old[0])
            )
        if ALL in bindings.names:
            # What `from module import *` gives changes by the names added or removed.
            before = exported_names(old[0])
            after = exported_names(new[0]) if new is not None else set()
            if before is None or after is None:
                raise Untraceable("__all__ changed in a way that is not a plain list")
            # The names added or removed, for star imports, and __all__ itself, for
            # code that reads it (a test checking the public API).
            bindings.names = bindings.names | (before ^ after)
        # A body line seen running at import: module-level code called the
        # function, here or in a module importing it, and what that code bound
        # may have changed.
        names, attributes = _called_at_import(old[0], old[1] & self.store.import_time_lines(path))
        bindings.names |= names
        bindings.attributes |= attributes
        if bindings.names & {"__getattr__", "__dir__"}:
            # A module's own __getattr__ answers every attribute it lacks, by any name.
            raise Untraceable("the module's __getattr__ changed")
        for (owner, name), function in bindings.signatures.items():
            body = set(range(function.body[0].lineno, (function.end_lineno or 0) + 1))
            if not self.store.tests_covering(path, body):
                # No test runs it: whoever calls it can only be found by name.
                if owner is None:
                    bindings.names.add(name)
                else:
                    bindings.attributes.add(name)
        traced = TracedChange(names=bindings.names | bindings.attributes)
        for function in bindings.headers:
            body = set(range(function.body[0].lineno, (function.end_lineno or 0) + 1))
            for nodeid in self.store.tests_covering(path, body):
                traced.add(nodeid, f"runs {function.name}(), whose definition changed in {path}")
        rebound = {module: set(bindings.names)}
        if bindings.decorators or bindings.bases:
            sources = [old[0]] if new is None else [old[0], new[0]]
            tables = self._tables(module, sources, bindings)
            for other, registered in tables.names.items():
                rebound.setdefault(other, set()).update(registered)
            bindings.attributes |= tables.attributes
        if any(rebound.values()) or bindings.attributes:
            state = _State(names=rebound, attributes=set(bindings.attributes))
            # A docstring changed and nothing else: only the code that reads
            # __doc__ sees it. Through the library it does not spread further:
            # help text built from it is a value like any other output.
            spread = any(rebound.values()) or bindings.attributes != {"__doc__"}
            self._follow(module, state, traced, spread=spread)
        for owner, name in bindings.signatures:
            self._replaced_by_name(module, owner, name, traced)
        return traced

    def _tables(self, module: str, sources: list[str], bindings: Bindings) -> Tables:
        """The tables that take note of the definitions the change adds, removes or edits."""
        if self._registering is None:
            self._registering = Registering(
                {name: info.is_package for name, info in self.graph.modules.items()},
                lambda name: self._tree(str(self.graph.modules[name].path)),
            )
        trees = []
        for source in sources:
            with suppress(SyntaxError):
                trees.append(parse(source))
        return self._registering.tables(module, trees, bindings.decorators, bindings.bases)

    def _replaced_by_name(
        self, module: str, owner: str | None, name: str, traced: TracedChange
    ) -> None:
        """Tests that name a function whose signature changed, though they may never run it.

        ``patch("shop.api.fetch", autospec=True)`` refuses the calls the new
        signature does not allow. Through the test's own name for it only.
        """
        for file in self.test_files:
            outline = self._outline(str(file), current=True)
            if outline is None or not is_test_file(file):
                continue
            matcher = Matcher(modules={module}, module_attributes={owner or name})
            if owner is not None:
                matcher.modules.add(f"{module}.{owner}")
                matcher.module_attributes.add(name)
            dotted = ".".join(file.with_suffix("").parts)
            for base, aliases in _placed_imports(outline, dotted, False):
                for imported, alias in aliases:
                    place = imported if base is None else f"{base}.{imported}"
                    if (alias and place == module) or (base is not None and imported == owner):
                        matcher.modules.add(alias)
                    elif base == module and imported == name:
                        matcher.names.add(alias)
            if not matcher.may_match_reads(outline.reads):
                continue
            tree = self._tree(str(file), current=True)
            assert tree is not None
            everything, tests = _reads_in_test_file(tree, matcher, set())
            for test in [None] if everything else sorted(tests):
                nodeid = str(file) if test is None else f"{file}::{test}"
                traced.add(nodeid, f"names {name}(), whose signature changed")

    def trace_names(self, module: str, names: set[str], *, running: bool = True) -> TracedChange:
        """Tests that read any of ``names`` of ``module``, through any import of it.

        Unless ``running``, those that do by running the library are left to
        the caller, who gets the lines that read a name and knows who ran them.
        """
        traced = TracedChange(names=set(names))
        state = _State(names={module: set(names)})
        if names and module in self.graph.modules:
            self._follow(module, state, traced, running=running)
        elif names:  # a module of the test code
            self._test_files(module, state, _show(state), traced)
        return traced

    def readers_of(self, attribute: str) -> TracedChange:
        """Tests that read an attribute of this name, of whatever object, and the
        lines outside them that do."""
        matcher = Matcher(attributes={attribute})
        traced = TracedChange(names={attribute})
        for info in self.graph.modules.values():
            self._lines_reading(str(info.path), matcher, traced)
        for file in self.test_files:
            path = str(file)
            if not is_test_file(file):
                self._lines_reading(path, matcher, traced)
                continue
            outline = self._outline(path, current=True)
            tree = self._tree(path, current=True)
            if outline is None or tree is None or not matcher.may_match_reads(outline.reads):
                continue
            everything, tests = _reads_in_test_file(tree, matcher, set())
            for nodeid in [path] if everything else (f"{path}::{test}" for test in tests):
                traced.add(nodeid, f"reads {attribute}")
        return traced

    def _lines_reading(self, path: str, matcher: Matcher, traced: TracedChange) -> None:
        outline, tree = self._outline(path), self._tree(path)
        if outline is None or tree is None or not matcher.may_match_reads(outline.reads):
            return
        for reader in self._uses_of(("file", path), tree, matcher, strict=False).readers:
            traced.lines.setdefault(path, set()).update(reader.reads or reader.body)

    def _follow(
        self,
        module: str,
        state: _State,
        traced: TracedChange,
        *,
        spread: bool = True,
        running: bool = True,
    ) -> None:
        # A package's __main__ runs only as `python -m package`, never on import.
        changed = {module, *(name for name in state.names if name in self.graph.modules)}
        modules = sorted(
            name
            for name in self.graph.affected_by(changed) | changed
            if name in changed or name.split(".")[-1] != "__main__"
        )
        if spread:
            for _ in range(MAX_ROUNDS):
                before = state.size()
                for name in modules:
                    outline = self._source_outline(name)
                    matcher, imported = self._visible(outline, name, state)
                    if not matcher.may_match_reads(outline.reads):
                        use = ModuleUse()  # it names none of them anywhere
                    else:
                        tree = self._source_tree(name)
                        try:
                            use = self._uses_of(("module", name), tree, matcher)
                        except Untraceable as exc:
                            raise Untraceable(f"{self.graph.modules[name].path}: {exc}") from exc
                    state.add(name, use.names | imported)  # re-exported names belong here too
                    state.attributes |= use.attributes
                    self._called_on_import(name, use.readers, state, traced)
                if state.size() == before:
                    break
            else:
                raise Untraceable("the changed names keep spreading")
        shown = _show(state)
        traced.names = {n for names in state.names.values() for n in names} | state.attributes
        # Without spreading (a docstring), library code reading __doc__ reads
        # it of whatever it is given: only the tests' own reads count.
        for name in modules if spread else ():
            outline = self._source_outline(name)
            matcher, _ = self._visible(outline, name, state)
            if not matcher.may_match_reads(outline.reads):
                continue
            tree = self._source_tree(name)
            path = str(self.graph.modules[name].path)
            for reader in self._uses_of(("module", name), tree, matcher).readers:
                # Only a test that ran a line reading the binding saw its new value.
                lines = set(reader.reads or reader.body)
                traced.lines.setdefault(path, set()).update(lines)
                for nodeid in self.store.tests_covering(path, lines) if running else ():
                    traced.add(nodeid, f"runs {reader.name}(), which uses {shown}")
        self._test_files(module, state, shown, traced)

    def _called_on_import(
        self, module: str, readers: Iterable[Reader], state: _State, traced: TracedChange
    ) -> None:
        """Count as rebound each function the library calls on import that reads a rebound name.

        ``HOME = norm("/home")`` runs ``norm``, and ``norm`` calls ``check``: a
        change to ``check`` changes ``HOME``, though the code binding it only
        names ``norm``. Its tests see that through ``HOME``.
        """
        ran = None
        for reader in readers:
            if ran is None:
                ran = self.store.import_time_lines(str(self.graph.modules[module].path))
            if not ran & (reader.reads or reader.body):
                continue
            if _runs_outside_tests(reader.name):
                traced.everywhere.add(PurePosixPath("."))  # a hook of a plugin of the project
            if reader.owner is None:
                state.add(module, {reader.name})
            else:
                state.add(module, {reader.owner})
                state.attributes.add(reader.name)

    def _uses_of(
        self, key: object, tree: ast.Module, matcher: Matcher, *, strict: bool = True
    ) -> ModuleUse:
        """``uses(tree, matcher)``, worked out once per file and matcher (callers only read it)."""
        memo = (
            key,
            strict,
            frozenset(matcher.names),
            frozenset(matcher.attributes),
            frozenset(matcher.module_attributes),
            frozenset(matcher.modules),
        )
        known = self._uses.get(memo)
        if known is None:
            try:
                known = uses(tree, matcher, strict=strict)
            except Untraceable as exc:
                known = exc
            self._uses[memo] = known
        if isinstance(known, Untraceable):
            raise known
        return known

    def _visible(
        self, outline: Outline, module: str, state: _State, *, tests: bool = False
    ) -> tuple[Matcher, set[str]]:
        """How code in ``module`` can read rebound bindings, and the names it imports."""
        info = self.graph.modules.get(module)
        is_package = info.is_package if info is not None else False
        # A class member is reached through an instance or a subclass of its class,
        # and both are made by code that names the class: the class name is enough.
        matcher = Matcher(names=set(state.names.get(module, ())))
        imported: set[str] = set()
        for base, aliases in _placed_imports(outline, module, is_package):
            if base is not None:  # from base import name [as local]
                rebound = state.names.get(base, set())
                for name, local in aliases:
                    if name == "*":
                        imported |= {n for n in rebound if not n.startswith("_")}
                    elif name in rebound:
                        imported.add(local)
                    submodule = state.names.get(f"{base}.{name}")
                    if submodule:
                        matcher.modules.add(local)
                        matcher.module_attributes |= submodule
                continue
            for name, alias in aliases:  # import name [as alias]
                if alias:
                    rebound = state.names.get(name, set())
                    local = alias
                else:
                    local = name.split(".")[0]
                    rebound = state.under(local)
                if rebound:
                    matcher.modules.add(local)
                    matcher.module_attributes |= rebound
        if (
            tests
            and "__doc__" in state.attributes
            and any(
                (base if base is not None else name) in state.names
                for base, aliases in _placed_imports(outline, module, is_package)
                for name, _ in aliases
            )
        ):
            # A docstring of the module changed: a test reading __doc__ of
            # what it imports from there may be reading that one. Library
            # code reading __doc__ reads it of whatever it is given.
            matcher.attributes.add("__doc__")
        if tests:
            # patch("shop.api.fetch") names the module, without importing it here.
            for name, rebound in state.names.items():
                if rebound and "." in name:
                    matcher.modules.add(name)
                    matcher.module_attributes |= rebound
        matcher.names |= imported
        return matcher, imported

    def _test_files(self, module: str, state: _State, shown: str, traced: TracedChange) -> None:
        """Tests that read a rebound binding: directly, through a helper, or a fixture.

        Helper modules, conftest files and test files are followed like source
        modules: what they bind from a rebound name is rebound too, including
        their own helper functions. A fixture that reads one is followed by its
        name to the tests and fixtures that request it.
        """
        if not self._dotted:
            self._dotted = {f: ".".join(f.with_suffix("").parts) for f in self.test_files}
        files = self._dotted
        outlines = {f: o for f in files if (o := self._outline(str(f), current=True)) is not None}
        fixtures: set[str] = set()
        autouse: set[PurePosixPath] = set()  # files whose autouse fixture is affected
        for _ in range(MAX_ROUNDS):
            before = (state.size(), len(fixtures), len(autouse))
            for file, outline in outlines.items():
                name = files[file]
                matcher, imported = self._visible(outline, name, state, tests=True)
                own = state.names.setdefault(name, set())
                state.add(name, imported)
                if not (matcher or fixtures):
                    continue
                if matcher.may_match_reads(outline.reads):
                    tree = self._tree(str(file), current=True)
                    assert tree is not None  # it has an outline: it parses
                    use = self._uses_of(("file", file), tree, matcher, strict=False)
                    if not is_test_file(file) and any(
                        _runs_outside_tests(reader.name) for reader in use.readers
                    ):
                        # The hooks of a conftest.py serve the tests below it, those of
                        # a plugin module kept with the tests may serve any of them.
                        conftest = file.name == "conftest.py"
                        traced.everywhere.add(file.parent if conftest else PurePosixPath("."))
                    state.add(name, use.names)
                    state.add(
                        name,  # helper functions of the file
                        (
                            reader.name
                            for reader in use.readers
                            if reader.owner is None and not reader.name.startswith("test")
                        ),
                    )
                for fixture in outline.fixtures:
                    requested = set(fixture.parameters) & fixtures
                    if requested or fixture.name in own or matcher.matches_reads(fixture.reads):
                        fixtures.add(fixture.name)
                        if fixture.autouse:
                            autouse.add(file)
            if (state.size(), len(fixtures), len(autouse)) == before:
                break
        else:
            raise Untraceable("the changed names keep spreading through the tests")
        scopes = [f.parent for f in autouse if f.name == "conftest.py"]
        for file, outline in outlines.items():
            if not is_test_file(file):
                continue
            path = str(file)
            if any(is_in_scope(path, directory) for directory in traced.everywhere):
                traced.add(path, f"a pytest hook uses {shown}")
                continue
            if file in autouse or any(is_in_scope(path, directory) for directory in scopes):
                traced.add(path, f"an autouse fixture uses {shown}")
                continue
            matcher, _ = self._visible(outline, files[file], state, tests=True)
            if not matcher.may_match_reads(outline.reads) and not outline.requests & fixtures:
                continue  # it reads none of them, and requests no affected fixture
            tree = self._tree(path, current=True)
            assert tree is not None
            everything, tests = _reads_in_test_file(tree, matcher, fixtures)
            if everything:
                traced.add(path, f"uses {shown}, changed at import time")
            for test in sorted(tests):
                traced.add(f"{path}::{test}", f"uses {shown}, changed at import time")

    def _source_outline(self, module: str) -> Outline:
        path = str(self.graph.modules[module].path)
        outline = self._outline(path)
        if outline is None:
            raise Untraceable(f"cannot read {path}")
        return outline

    def _outline(self, path: str, *, current: bool = False) -> Outline | None:
        key = (path, current)
        if key not in self._outlined:
            source = (self.read_current if current else self.read_source)(path)
            if source is None:
                self._outlined[key] = None
            elif self.outlines is not None:
                self._outlined[key] = self.outlines.get(source)
            else:
                tree = self._tree(path, current=current)
                self._outlined[key] = outline_of(tree) if tree is not None else None
        return self._outlined[key]

    def _source_tree(self, module: str) -> ast.Module:
        path = str(self.graph.modules[module].path)
        tree = self._tree(path)
        if tree is None:
            raise Untraceable(f"cannot read {path}")
        return tree

    def _tree(self, path: str, *, current: bool = False) -> ast.Module | None:
        key = (path, current)
        if key not in self._trees:
            source = (self.read_current if current else self.read_source)(path)
            try:
                self._trees[key] = parse(source) if source is not None else None
            except SyntaxError:
                self._trees[key] = None
        return self._trees[key]


def _called_at_import(source: str, lines: set[int]) -> tuple[set[str], set[str]]:
    """Functions and methods with a changed body line that runs at import time.

    The lines given are those seen running at import, so the function was
    called then. Functions as names, methods as attributes.
    """
    try:
        tree = parse(source)
    except SyntaxError:
        return set(), set()

    def touched(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
        body = function.body
        if len(body) > 1 and _is_docstring(body[0]):
            body = body[1:]  # its docstring is not code that ran
        first = body[0].lineno
        return any(first <= line <= (function.end_lineno or first) for line in lines)

    names: set[str] = set()
    attributes: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and touched(node):
            names.add(node.name)
        elif isinstance(node, ast.ClassDef):
            for member in node.body:
                if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef) and touched(member):
                    attributes.add(member.name)
    return names, attributes


def _reads_in_test_file(
    tree: ast.Module, matcher: Matcher, fixtures: set[str]
) -> tuple[bool, set[str]]:
    """Where a test file reads a changed binding: everywhere, or in these tests.

    A test that reads one (in its body, or its decorators such as
    ``parametrize``) or requests an affected fixture is affected alone; a test
    class that does outside its tests, as a whole. Module-level code that reads
    one can reach any test of the file.
    """
    tests: set[str] = set()
    for statement in tree.body:
        if isinstance(statement, ast.Import | ast.ImportFrom):
            continue
        if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
            if _is_hook(statement.name) and _affected(statement, matcher, fixtures):
                return True, set()  # a pytest hook or xunit setup reaches every test
            if statement.name.startswith("test") and _affected(statement, matcher, fixtures):
                tests.add(statement.name)
            continue
        if isinstance(statement, ast.ClassDef):
            if not is_test_class(statement):
                continue  # a helper class: followed by its name, like a helper function
            methods = [
                part
                for part in statement.body
                if isinstance(part, ast.FunctionDef | ast.AsyncFunctionDef)
            ]
            outside = [
                *statement.decorator_list,
                *statement.bases,
                *(part for part in statement.body if part not in methods),
            ]
            setup = [m for m in methods if not m.name.startswith("test")]
            if any(matcher.matches(part) for part in outside) or any(
                _affected(m, matcher, fixtures) for m in setup
            ):
                tests.add(statement.name)
                continue
            for method in methods:
                if method.name.startswith("test") and _affected(method, matcher, fixtures):
                    tests.add(f"{statement.name}::{method.name}")
            continue
        if not matcher.matches(statement):
            continue
        try:
            bound_names(statement)  # an assignment is followed by the names it binds
        except Untraceable:
            return True, set()  # code run for its effect can reach any test of the file
    return False, tests


_XUNIT = {
    "setup_module",
    "teardown_module",
    "setup_function",
    "teardown_function",
    "setUpModule",
    "tearDownModule",
}


def _is_hook(name: str) -> bool:
    """Functions pytest calls for the whole file: hooks and module-level setup."""
    return name.startswith("pytest_") or name in _XUNIT


def _runs_outside_tests(name: str) -> bool:
    """Whether a function is a pytest hook that runs while no test does.

    What ``pytest_runtest_setup`` and the like run is recorded for each test.
    """
    return name.startswith("pytest_") and not name.startswith("pytest_runtest_")


def _affected(
    function: ast.FunctionDef | ast.AsyncFunctionDef, matcher: Matcher, fixtures: set[str]
) -> bool:
    if matcher.matches(function) or set(_parameters(function)) & fixtures:
        return True
    return any(  # @pytest.mark.usefixtures("name")
        isinstance(node, ast.Constant) and node.value in fixtures
        for decorator in function.decorator_list
        for node in ast.walk(decorator)
    )


_Imports = list[tuple[str | None, tuple[tuple[str, str], ...]]]


def _placed_imports(outline: Outline, module: str, is_package: bool) -> _Imports:
    """``_imports``, from a file's outline."""
    key = ("placed", module, is_package)
    cached = outline.worked_out.get(key)
    if cached is not None:
        return cast(_Imports, cached)
    found: _Imports = []
    for base, level, names in outline.imports:
        if base is None:
            found.append((None, names))
            continue
        statement = ImportStatement(module=base, names=tuple(n for n, _ in names), level=level)
        placed = absolute_module(statement, module, is_package=is_package)
        if placed is not None:
            found.append((placed, names))
    outline.worked_out[key] = found
    return found


def _imports(tree: ast.Module, module: str, is_package: bool) -> _Imports:
    """The imports anywhere in ``tree``, listed once and kept on it.

    ``(base, ((name, local), ...))`` for ``from base import name as local``;
    ``(None, ((name, alias or ""), ...))`` for ``import name as alias``. An
    import whose module cannot be placed is left out.
    """
    kept: dict[tuple[str, bool], _Imports] | None = getattr(tree, "_impacta_imports", None)
    if kept is None:
        kept = {}
        tree._impacta_imports = kept  # type: ignore[attr-defined]
    cached = kept.get((module, is_package))
    if cached is not None:
        return cached
    found: _Imports = []
    for node in _statements(tree):
        if isinstance(node, ast.ImportFrom):
            statement = ImportStatement(
                module=node.module or "",
                names=tuple(a.name for a in node.names),
                level=node.level,
            )
            base = absolute_module(statement, module, is_package=is_package)
            if base is not None:
                found.append((base, tuple((a.name, a.asname or a.name) for a in node.names)))
        elif isinstance(node, ast.Import):
            found.append((None, tuple((a.name, a.asname or "") for a in node.names)))
    kept[(module, is_package)] = found
    return found


def _statements(tree: ast.AST) -> list[ast.AST]:
    """Every statement in ``tree``, nested ones included, without walking expressions."""
    found: list[ast.AST] = []
    pending: list[ast.AST] = [tree]
    while pending:
        for child in ast.iter_child_nodes(pending.pop()):
            if isinstance(child, ast.stmt | ast.excepthandler | ast.match_case):
                found.append(child)
                pending.append(child)
    return found


def _fixtures(tree: ast.Module) -> list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, bool]]:
    """Fixture functions of a module or its classes, with whether each is autouse."""
    cached = getattr(tree, "_impacta_fixtures", None)
    if cached is not None:
        return cast(list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, bool]], cached)
    found = []
    for node in _statements(tree):  # a fixture is a def: no need to walk expressions
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        for decorator in node.decorator_list:
            call = decorator.func if isinstance(decorator, ast.Call) else decorator
            name = call.attr if isinstance(call, ast.Attribute) else getattr(call, "id", "")
            if name == "fixture":
                # autouse=<anything but a literal false> may be on: count it as on.
                autouse = isinstance(decorator, ast.Call) and any(
                    k.arg == "autouse"
                    and not (isinstance(k.value, ast.Constant) and not k.value.value)
                    for k in decorator.keywords
                )
                found.append((node, autouse))
                break
    tree._impacta_fixtures = found  # type: ignore[attr-defined]
    return found


def _parameters(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    args = function.args
    return [a.arg for a in (*args.posonlyargs, *args.args, *args.kwonlyargs)]


def _show(state: _State) -> str:
    names = sorted({n for names in state.names.values() for n in names} | state.attributes)
    return ", ".join(names[:3]) + ("…" if len(names) > 3 else "")


def changed_tests_by_name(
    file: str, old: tuple[str, set[int]], new: tuple[str, set[int]]
) -> list[str] | None:
    """Tests of an edited test file that its changes outside any test can reach.

    ``old`` and ``new`` are the file before and after, each with its changed
    lines. A changed helper function, fixture, constant or import is followed by
    name to the tests that read it or request it, inside the file. Returns
    ``None`` when the change cannot be followed that way (code run for its
    effect, an autouse fixture), and the whole file has to run.
    """
    try:
        new_tree = parse(new[0])
        old_tree = parse(old[0])
        bindings = compare(
            changed_bindings(*old, other=new[0]), changed_bindings(*new, other=old[0])
        )
    except (Untraceable, SyntaxError):
        return None
    names = set(bindings.names)
    if any(_is_hook(name) for name in names):
        return None
    # An edited helper or fixture body rebinds its name, whether the edit added
    # lines to it (seen in the new file) or only removed some (seen in the old).
    for tree, lines in ((new_tree, new[1]), (old_tree, old[1])):
        for node in tree.body:
            if (
                isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
                and not node.name.startswith("test")
                and set(range(node.lineno, (node.end_lineno or node.lineno) + 1)) & lines
            ):
                if _is_hook(node.name):
                    return None
                names.add(node.name)
    # A fixture that was autouse before the change ran for every test of its
    # scope, whether or not they ask for it: turning that off reaches them all.
    was_autouse = {function.name for function, autouse in _fixtures(old_tree) if autouse}
    if names & was_autouse:
        return None
    fixtures: set[str] = set()
    for _ in range(MAX_ROUNDS):
        before = (len(names), len(fixtures))
        matcher = Matcher(names=set(names))
        try:
            use = uses(new_tree, matcher, strict=False)
        except Untraceable:
            return None
        names |= use.names
        names |= {r.name for r in use.readers if r.owner is None and not r.name.startswith("test")}
        for function, is_autouse in _fixtures(new_tree):
            if function.name in names or set(_parameters(function)) & fixtures:
                if is_autouse or function.name in was_autouse:
                    return None
                fixtures.add(function.name)
        if (len(names), len(fixtures)) == before:
            break
    everything, tests = _reads_in_test_file(new_tree, Matcher(names=names), fixtures)
    if everything:
        return None
    return [f"{file}::{test}" for test in sorted(tests)]


def imports_any(
    tree: ast.Module, helpers: set[PurePosixPath], file: PurePosixPath | None = None
) -> bool:
    """Whether a module imports one of the helper modules.

    Absolute imports are matched by module name; relative ones, given the
    importing ``file``, by the path they resolve to (``from . import X`` in
    ``tests/test_a.py`` reaches ``tests/__init__.py`` and ``tests/X.py``).
    """
    if not helpers:
        return False
    stems = {h.stem if h.name != "__init__.py" else h.parent.name for h in helpers}
    if any(name.split(".")[-1] in stems for name, _line in pytest_plugins(tree)):
        return True
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(alias.name.split(".")[-1] in stems for alias in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            if node.level and file is not None:
                if _relative_targets(node, file) & helpers:
                    return True
                continue
            parts = (node.module or "").split(".")
            if parts[-1] in stems or any(a.name in stems for a in node.names):
                return True
    return False


def _relative_targets(node: ast.ImportFrom, file: PurePosixPath) -> set[PurePosixPath]:
    """Files a relative import in ``file`` can load."""
    base = file.parent
    for _ in range(node.level - 1):
        base = base.parent
    if node.module:
        base = base.joinpath(*node.module.split("."))
    targets = {base / "__init__.py", base.with_suffix(".py")} if node.module else set()
    targets.add(base / "__init__.py")
    for alias in node.names:
        targets |= {base / f"{alias.name}.py", base / alias.name / "__init__.py"}
    return targets


def helper_importers(
    files: list[PurePosixPath], read: SourceReader, changed: set[PurePosixPath]
) -> tuple[list[PurePosixPath], list[PurePosixPath]]:
    """Test files and conftest directories that import changed test helpers.

    A helper (``tests/base.py``) is a module under the test paths that pytest
    does not collect. Helpers that import a changed helper count as changed.
    """
    trees: dict[PurePosixPath, ast.Module] = {}
    for file in files:
        source = read(str(file))
        if source is None:
            continue
        try:
            trees[file] = parse(source)
        except SyntaxError:
            continue
    helpers = set(changed)
    for _ in range(MAX_ROUNDS):
        more = {
            file
            for file, tree in trees.items()
            if file not in helpers
            and not is_test_file(file)
            and file.name != "conftest.py"
            and imports_any(tree, helpers, file)
        }
        if not more:
            break
        helpers |= more
    importers = [f for f, t in trees.items() if is_test_file(f) and imports_any(t, helpers, f)]
    conftests = [
        f.parent for f, t in trees.items() if f.name == "conftest.py" and imports_any(t, helpers, f)
    ]
    return importers, conftests
