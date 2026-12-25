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
import builtins
import re
from collections.abc import Callable, Iterable, Iterator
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
from impacta.calling import last_name
from impacta.discovery import is_test_file
from impacta.graph import DependencyGraph
from impacta.hints import READERS
from impacta.imports import ImportStatement, absolute_module, pytest_plugins
from impacta.outlines import Outline, OutlineCache, outline_of
from impacta.parsing import definitions, parse
from impacta.reaching import runs_anything
from impacta.registering import Registering, Tables
from impacta.rules import is_in_scope
from impacta.store import CoverageMap
from impacta.test_changes import changed_tests, is_test_class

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
    _bases: dict[str, set[str]] | None = None  # the classes of the project, with their bases
    # What is given by name to code outside the project, which may read annotations;
    # None in it when the project's own reads them on import.
    _handed: set[str | None] | None = None
    _data: list[str] | None = None  # the text of the other files the tests read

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
        called = TracedChange(names=set())
        for class_name, name in sorted(bindings.methods.keys() | bindings.added.keys()):
            went = bindings.methods.get((class_name, name))
            came = bindings.added.get((class_name, name))
            if not self._method(path, class_name, name, went, came, called):
                bindings.names.add(class_name)
        sources = [old[0]] if new is None else [old[0], new[0]]
        for class_name, name in sorted(bindings.values):
            if not self._class_value(class_name, name, sources, called):
                bindings.rebind(class_name, name)
        for (owner, name), function in bindings.signatures.items():
            if (owner, name) in bindings.defaults and (
                self.store.import_time_lines(path) & _body_of(function)
            ):
                bindings.names.add(owner or name)  # what was made on import may differ
            if not self.store.tests_covering(path, _body_of(function)):
                # No test runs it: whoever calls it can only be found by name.
                if owner is None:
                    bindings.names.add(name)
                else:
                    bindings.attributes.add(name)
        called.names = bindings.names | bindings.attributes
        traced = called
        for function in bindings.headers:
            for nodeid in self.store.tests_covering(path, _body_of(function)):
                traced.add(nodeid, f"runs {function.name}(), whose definition changed in {path}")
        rebound = {module: set(bindings.names)}
        if bindings.decorators or bindings.bases:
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

    def _is_abstract(self, name: str) -> bool:
        """Whether a class may have to define a method of this name to be of any use."""
        if name in _ABSTRACT:
            return True
        declared = re.compile(
            rf"abstractmethod\b[^\n]*\n(?:[ \t]*@[^\n]*\n)*[ \t]*(?:async[ \t]+)?def {name}\b"
        )
        sources = (self.read_source(str(info.path)) for info in self.graph.modules.values())
        return any(source and declared.search(source) for source in sources)

    def _method(
        self,
        path: str,
        class_name: str,
        name: str,
        went: ast.FunctionDef | ast.AsyncFunctionDef | None,
        came: ast.FunctionDef | ast.AsyncFunctionDef | None,
        traced: TracedChange,
    ) -> bool:
        """Add the tests that call a method that went or came; False to follow its class.

        A method is called by its name, so the code that says the name is enough.
        Unless Python calls it, or a library does, or code run on import.
        """
        if came is not None and _is_wrapped(came):
            return False  # a validator, or a method the subclasses now have to define
        if went is not None:
            if self._is_abstract(name):
                return False  # without it, no object can be made
            if self.store.import_time_lines(path) & _body_of(went):
                return False  # what was made on import may have used it
            if self.store.tests_covering(path, _body_of(went)):
                return True  # the tests that ran it are known
            if _is_wrapped(went):
                return False
        if _is_special(name) or name in _ASKED_FOR or self._extends_elsewhere(class_name):
            return False
        found = self._asking_for(name, class_name)
        if found is None:
            return False
        change = "no longer has" if came is None else "now has"
        reason = f"uses {name}(), which {class_name} {change}"
        for file, lines in found.lines.items():
            traced.lines.setdefault(file, set()).update(lines)
            for nodeid in self.store.tests_covering(file, lines):
                traced.add(nodeid, reason)
        for nodeid in found.tests:
            traced.add(nodeid, reason)
        return True

    def _class_value(
        self, class_name: str, name: str, sources: Iterable[str], traced: TracedChange
    ) -> bool:
        """Add the tests that read a value set in the body of a class; False to follow the class.

        It is read by its name, as a method is called by its own. Unless Python reads
        it, or a library the class is given to, or code run on import.
        """
        if (
            _is_special(name)
            or name in _ASKED_FOR
            or self._extends_elsewhere(class_name)
            or self._hints_seen(class_name, None)
            or self._is_built_from(class_name)
            or any(_reads_in_class_body(source, class_name, name) for source in sources)
            or self._is_in_data(name)
            or self._is_read_on_import(name)
        ):
            return False
        found = self._asking_for(name, class_name)
        if found is None:
            return False
        reason = f"reads {class_name}.{name}, which changed"
        for file, lines in found.lines.items():
            traced.lines.setdefault(file, set()).update(lines)
            for nodeid in self.store.tests_covering(file, lines):
                traced.add(nodeid, reason)
        for nodeid in found.tests:
            traced.add(nodeid, reason)
        return True

    def _is_built_from(self, class_name: str) -> bool:
        """Whether what the class body holds makes something else of the class: a data
        class's fields, the members of an enumeration."""
        below, above = self._family(class_name)
        if not above.isdisjoint(_BUILT_FROM_BODY):
            return True
        return any(
            outline is not None
            and any(
                called.lstrip(".") in _BUILT_FROM_BODY and given in below
                for called, given in outline.handed
            )
            for outline in (self._outline(str(info.path)) for info in self.graph.modules.values())
        )

    def _is_in_data(self, name: str) -> bool:
        """Whether a file the tests read, a template say, holds the name of an attribute."""
        if self._data is None:
            texts = (
                self.store.baseline_text(path)
                for path in sorted(self.store.files_read())
                if not path.endswith(".py")
            )
            self._data = [text for text in texts if text]
        return any(name in text for text in self._data)

    def _is_read_on_import(self, name: str) -> bool:
        """Whether code outside any function reads an attribute of this name."""
        matcher = Matcher(attributes={name}, spelled=True)
        files = [str(info.path) for info in self.graph.modules.values()]
        files += [str(file) for file in self.test_files if not is_test_file(file)]
        for path in files:
            outline = self._outline(path)
            if outline is None or not matcher.may_match_reads(outline.reads):
                continue
            tree = self._tree(path)
            if tree is None:
                continue
            if self._uses_of(("file", path), tree, matcher, strict=False).at_import:
                return True
        return False

    def _asking_for(self, name: str, class_name: str) -> TracedChange | None:
        """The tests and the lines of the library that may ask a ``class_name`` for ``name``.

        Those that read it by name, ran the method of a base class it takes the
        place of, say the name or a part of it in a string, for ``getattr``, or
        list what the class has. None when code run on import does.
        """
        found = self.readers_of(name, spelled=True)
        below, above = self._family(class_name)
        searched: list[tuple[str, set[int] | None]] = []
        if self._listed_on_import(below):
            return None
        for file, tree in self._defining(above):
            own: set[int] = set()
            for node in definitions(tree):
                if isinstance(node, ast.ClassDef) and node.name in above:
                    own.update(range(node.lineno, (node.end_lineno or node.lineno) + 1))
                    if node.name not in below:
                        searched += [(file, _body_of(m)) for m in _methods(node) if m.name == name]
            lines = _listing_lines(tree)
            if lines is not None:
                # What stands beside a class is often given some other one.
                here = self._outline(file)
                beside = here is None or below.isdisjoint(here.summary.bases)
                lines &= own if beside else own | lines - self.store.import_time_lines(file)
            searched.append((file, lines))
        said = _Said(name)
        for info in self.graph.modules.values():
            file = str(info.path)
            if said.may_be_in(self.read_source(file) or ""):
                searched.append((file, _lines_saying(self._tree(file), said)))
        for test_file in self.test_files:
            file = str(test_file)
            text = self.read_current(file) or ""
            if said.may_be_in(text) or any(word in text for word in _MemberLists.WORDS):
                lines = _lines_saying(self._tree(file, current=True), said, lists=True)
                if not is_test_file(test_file):
                    searched.append((file, lines))
                    continue
                if lines == set():
                    continue
                tests = changed_tests(text, file, lines, (text, set())) if lines else None
                for nodeid in [file] if tests is None else tests:
                    found.add(nodeid, f"asks for {name}")
        for file, lines in searched:
            if lines is None:
                return None
            found.lines.setdefault(file, set()).update(lines)
        for file, lines in found.lines.items():
            if lines & self.store.import_time_lines(file):
                return None
        return found

    def _listed_on_import(self, classes: set[str]) -> bool:
        """Whether one of ``classes`` is handed, on import, to code that may go
        through what it has: a decorator, or a call outside any function."""
        for info in self.graph.modules.values():
            text = self.read_source(str(info.path)) or ""
            if not any(name in text for name in classes):
                continue
            tree = self._tree(str(info.path))
            pending: list[ast.AST] = [tree] if tree is not None else []
            while pending:
                node = pending.pop()
                given: list[ast.expr] = []
                if isinstance(node, ast.ClassDef) and node.name in classes:
                    given = node.decorator_list
                elif isinstance(node, ast.Call):
                    handed = [*node.args, *(k.value for k in node.keywords)]
                    names = {
                        last_name(x) for x in handed if isinstance(x, ast.Name | ast.Attribute)
                    }
                    given = [] if names.isdisjoint(classes) else [node.func]
                if any(self._goes_through(last_name(function)) for function in given):
                    return True
                if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
                    pending.extend(ast.iter_child_nodes(node))
        return False

    def _goes_through(self, function: str) -> bool:
        """Whether a function may list what a class it is given has."""
        if function in _PLAIN_TAKERS:
            return False
        found = False
        for info in self.graph.modules.values():
            if f" {function}" not in (self.read_source(str(info.path)) or ""):
                continue
            tree = self._tree(str(info.path))
            for node in definitions(tree) if tree is not None else ():
                if node.name == function:
                    found = True
                    lists = _MemberLists(node)
                    if any(lists(inner) for inner in ast.walk(node)):
                        return True
        return not found

    def _family(self, class_name: str) -> tuple[set[str], set[str]]:
        """A class with its subclasses, and those with every class they inherit from."""
        if self._bases is None:
            self._bases = {}
            for info in self.graph.modules.values():
                outline = self._outline(str(info.path))
                for name, bases in outline.summary.bases.items() if outline is not None else ():
                    self._bases.setdefault(name, set()).update(bases)
        below, above = {class_name}, set[str]()
        while more := {n for n, bases in self._bases.items() if bases & below} - below:
            below |= more
        pending = set(below)
        while pending:
            above |= pending
            pending = {base for n in pending for base in self._bases.get(n, ())} - above
        return below, above

    def _defining(self, classes: set[str]) -> Iterator[tuple[str, ast.Module]]:
        """The files of the library that define one of ``classes``."""
        for info in self.graph.modules.values():
            path = str(info.path)
            outline = self._outline(path)
            if outline is not None and not classes.isdisjoint(outline.summary.bases):
                tree = self._tree(path)
                if tree is not None:
                    yield path, tree

    def _extends_elsewhere(self, class_name: str) -> bool:
        """Whether a class, or a subclass of it, has a base from outside the project.

        That code may call its methods, by names no file here shows.
        """
        _, above = self._family(class_name)
        known = self._bases.keys() if self._bases is not None else set[str]()
        return not above - {class_name} <= known | _PLAIN_BASES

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

    def readers_of(self, attribute: str, *, spelled: bool = False) -> TracedChange:
        """Tests that read an attribute of this name, of whatever object, and the
        lines outside them that do.

        Unless ``spelled``, one read by a name worked out at run time may be it.
        """
        matcher = Matcher(attributes={attribute}, spelled=spelled)
        traced = TracedChange(names={attribute})
        for info in self.graph.modules.values():
            self._lines_reading(str(info.path), matcher, traced)
        for file in self.test_files:
            path = str(file)
            if not is_test_file(file):
                self._lines_reading(path, matcher, traced)
                continue
            outline = self._outline(path, current=True)
            if outline is None or not matcher.may_match_reads(outline.reads):
                continue
            tree = self._tree(path, current=True)
            if tree is None:
                continue
            everything, tests = _reads_in_test_file(tree, matcher, set())
            for nodeid in [path] if everything else (f"{path}::{test}" for test in tests):
                traced.add(nodeid, f"reads {attribute}")
        return traced

    def is_said(self, name: str) -> bool:
        """Whether a string of the project's code says a name, for ``getattr`` to read it by."""
        said = _Said(name)
        library = [(str(info.path), False) for info in self.graph.modules.values()]
        return any(
            said.may_be_in((self.read_current if current else self.read_source)(path) or "")
            and _lines_saying(self._tree(path, current=current), said) != set()
            for path, current in [*library, *((str(file), True) for file in self.test_files)]
        )

    def _lines_reading(self, path: str, matcher: Matcher, traced: TracedChange) -> None:
        outline = self._outline(path)
        if outline is None or not matcher.may_match_reads(outline.reads):
            return
        tree = self._tree(path)
        if tree is None:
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
        hinted = False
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
                            hinted = hinted or use.hinted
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
        if hinted:
            self._reading_hints(shown, traced, running=running)
        self._test_files(module, state, shown, traced)

    def _reading_hints(self, shown: str, traced: TracedChange, *, running: bool) -> None:
        """Add the tests that read annotations, some of which name a rebound type."""
        reason = f"reads annotations, and some name {shown}"
        for info in self.graph.modules.values():
            path = str(info.path)
            outline = self._outline(path)
            if outline is None or not outline.hint_lines:
                continue
            traced.lines.setdefault(path, set()).update(outline.hint_lines)
            for nodeid in (
                self.store.tests_covering(path, set(outline.hint_lines)) if running else ()
            ):
                traced.add(nodeid, reason)
        matcher = Matcher(names=set(READERS), attributes=set(READERS), spelled=True)
        for file in self.test_files:
            outline = self._outline(str(file), current=True)
            if outline is None or not is_test_file(file):
                continue
            if matcher.may_match_reads(outline.reads):
                tree = self._tree(str(file), current=True)
                assert tree is not None  # it has an outline: it parses
                everything, tests = _reads_in_test_file(tree, matcher, set())
                for test in [None] if everything else sorted(tests):
                    traced.add(str(file) if test is None else f"{file}::{test}", reason)

    def _hints_seen(self, owner: str | None, name: str | None) -> bool:
        """Whether something may read the annotations of a class or a function of the library.

        A library it is given to, by a decorator, a call or a base class; or code
        of the project that reads some on import, of what it cannot be told.
        """
        if self._handed is None:
            self._handed = self._given_away()
        if None in self._handed or name in self._handed:
            return True
        if owner is None:
            return False
        below, _ = self._family(owner)
        return not below.isdisjoint(self._handed) or self._extends_elsewhere(owner)

    def _given_away(self) -> set[str | None]:
        library = [str(info.path) for info in self.graph.modules.values()]
        outlines = [(path, self._outline(path)) for path in library]
        tests = [(str(file), self._outline(str(file), current=True)) for file in self.test_files]
        found: set[str | None] = set()
        # What asks for no annotation, or whose lines tell who read some.
        plain = {*_PLAIN_TAKERS, *_PLAIN_DECORATORS, *_OF_PYTEST, *READERS}
        for path, outline in outlines:
            if outline is None or outline.hint_lines & {0, *self.store.import_time_lines(path)}:
                return {None}
            plain.update(part.name for part in outline.summary.parts)
            plain.update(outline.summary.bases)
        for _, outline in [*outlines, *tests]:
            for called, given in outline.handed if outline is not None else ():
                if called.lstrip(".") not in plain:
                    found.add(given)
        return found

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
            matcher.spelled,
        )
        known = self._uses.get(memo)
        if known is None:
            try:
                seen = self._hints_seen if isinstance(key, tuple) and key[0] == "module" else None
                known = uses(tree, matcher, strict=strict, hints_seen=seen)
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


# The methods the standard library's abstract classes (``collections.abc``) ask for.
_ABSTRACT = frozenset(
    {
        *("__aiter__", "__anext__", "__await__", "__buffer__", "__call__", "__contains__"),
        *("__delitem__", "__getitem__", "__hash__", "__iter__", "__len__", "__next__"),
        *("__setitem__", "add", "asend", "athrow", "discard", "insert", "send", "throw"),
    }
)


# What Python or its library may ask of any object it is given: a file, a mapping.
_ASKED_FOR = frozenset(
    {"close", "fileno", "flush", "isatty", "items", "keys", "read", "readline", "seek", "write"}
)
# Bases that call no method of a subclass but the special ones.
_PLAIN_BASES = frozenset(
    {
        *dir(builtins),
        *("ABC", "ABCMeta", "Generic", "Protocol", "NamedTuple", "TypedDict"),
        *("Enum", "EnumMeta", "Flag", "IntEnum", "IntFlag", "StrEnum"),
    }
)
# Bases and decorators that make something of all the values in a class's body.
_BUILT_FROM_BODY = frozenset(
    {
        *("Enum", "EnumMeta", "Flag", "IntEnum", "IntFlag", "StrEnum", "NamedTuple", "TypedDict"),
        *("dataclass", "dataclass_transform", "attrs", "define", "frozen", "mutable", "s"),
        *("Structure", "Union", "type"),
    }
)
# Decorators that leave a method to be called by its name.
_PLAIN_DECORATORS = frozenset(
    {
        *("property", "cached_property", "getter", "setter", "deleter", "staticmethod"),
        *("classmethod", "lru_cache", "cache", "contextmanager", "asynccontextmanager"),
        *("final", "overload", "override", "wraps"),
    }
)

# What a class may be given to, or decorated with, without its methods being listed.
_PLAIN_TAKERS = frozenset(
    {
        *(set(dir(builtins)) - {"dir", "vars"}),
        *("dataclass", "final", "runtime_checkable", "total_ordering", "unique"),
        *("attrs", "define", "frozen", "mutable", "s"),
        *("NewType", "ParamSpec", "TypeVar", "assert_type", "cast", "reveal_type"),
        *("field", "namedtuple", "partial"),
    }
)


# What a test gives a class to, that asks nothing of its annotations.
_OF_PYTEST = frozenset({"approx", "fixture", "param", "parametrize", "raises", "warns"})


def _reads_in_class_body(source: str, class_name: str, name: str) -> bool:
    """Whether the body of a class reads a name it sets, while the class is made."""
    with suppress(SyntaxError):
        for node in parse(source).body:
            if not isinstance(node, ast.ClassDef) or node.name != class_name:
                continue
            pending: list[ast.AST] = list(node.body)
            while pending:
                part = pending.pop()
                if isinstance(part, ast.Name) and (part.id, type(part.ctx)) == (name, ast.Load):
                    return True
                if isinstance(part, ast.FunctionDef | ast.AsyncFunctionDef):
                    # Its decorators and defaults; the body runs later, and sees no such name.
                    pending += [*part.decorator_list, part.args]
                else:
                    pending.extend(ast.iter_child_nodes(part))
    return False


def _is_wrapped(method: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """Whether a decorator may hand the method to code that calls it on its own."""
    return any(last_name(d) not in _PLAIN_DECORATORS for d in method.decorator_list)


class _Said:
    """Finds the strings that say a name, or a part of it to complete while running.

    ``"visit_leaf"``, and for ``visit_leaf`` too ``"visit_" + kind``, ``"visit_%s"``
    or ``f"{action}_leaf"``.
    """

    def __init__(self, name: str) -> None:
        cuts = [
            i
            for i in range(1, len(name))
            if (name[i - 1] == "_" and i > 1) or (name[i].isupper() and name[i - 1].islower())
        ]
        starts = [name[:i] for i in cuts]
        # "leaf" alone is any word: what completes it says "visit_" itself.
        ends = [name[i - 1 :] if name[i - 1] == "_" else name[i:] for i in cuts]
        self._name = name
        self._parts = [start + mark for start in starts for mark in "\"'%{"]
        self._parts += [mark + end for end in ends for mark in ('"', "'", "%s", "}")]
        self._said = re.compile(
            "|".join(
                [
                    rf"\b{name}\b",
                    *(rf"\b{start}(?:$|[%{{])" for start in starts),
                    *(rf"(?:^|%s|\}}){end}\b" for end in ends),
                ]
            )
        )

    def may_be_in(self, text: str) -> bool:
        return self._name in text or any(part in text for part in self._parts)

    def is_in(self, string: str) -> bool:
        return self._said.search(string) is not None


class _MemberLists:
    """Finds the code that goes through all a class has: ``dir(x)``, ``vars(x)``,
    ``x.__dict__.items()``, a metaclass that loops over what the class defines.

    What an object holds itself (``self.__dict__``) are no methods, and
    ``x.__dict__["name"]`` asks for one thing.
    """

    WORDS = ("dir(", "vars(", "getmembers", "__dict__")

    def __init__(self, tree: ast.AST) -> None:
        self._one: set[int] = set()  # the nodes only asked for one thing, or given more
        self._given: set[int] = set()  # what a metaclass is given to make the class from
        for node in ast.walk(tree):
            if isinstance(node, ast.Subscript):
                self._one.add(id(node.value))
            elif isinstance(node, ast.Compare):
                self._one.update(id(x) for x in node.comparators)
            elif isinstance(node, ast.Assign):
                if any(isinstance(x, ast.Attribute) and x.attr == "__dict__" for x in node.targets):
                    self._one.update(id(x) for x in ast.walk(node.value))  # one object to another
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr in {"get", "pop", "setdefault", "update"}:
                    self._one.add(id(node.func.value))
                    owner = node.func.value
                    if isinstance(owner, ast.Attribute) and owner.attr == "__dict__":
                        self._one.update(id(y) for x in node.args for y in ast.walk(x))
                elif node.func.attr in {"__new__", "__init__"}:
                    self._one.update(id(x) for x in node.args)
            elif isinstance(node, ast.FunctionDef) and node.name in {"__new__", "__init__"}:
                given = [a.arg for a in node.args.args]
                if len(given) == 4 and given[0] != "self":
                    self._given.update(
                        id(x)
                        for x in ast.walk(node)
                        if isinstance(x, ast.Name) and x.id == given[3]
                    )

    def __call__(self, node: ast.AST) -> bool:
        if id(node) in self._one:
            return False
        if isinstance(node, ast.Call):
            name = last_name(node.func)
            if name == "vars":
                return bool(node.args) and not _is_self(node.args[0])
            return name in {"dir", "getmembers", "getmembers_static"} and bool(node.args)
        if isinstance(node, ast.Attribute):
            loaded = node.attr == "__dict__" and isinstance(node.ctx, ast.Load)
            return loaded and not _is_self(node.value)
        return id(node) in self._given


def _is_self(node: ast.expr) -> bool:
    return isinstance(node, ast.Name) and node.id == "self"


def _methods(node: ast.ClassDef) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [m for m in node.body if isinstance(m, ast.FunctionDef | ast.AsyncFunctionDef)]


def _lines_saying(tree: ast.Module | None, said: _Said, *, lists: bool = False) -> set[int] | None:
    """The lines inside functions with a string that says a name; None when one is outside them.

    Docstrings and ``__all__`` say names no code asks an object for. ``lists``
    adds the lines that go through all a class has.
    """
    if tree is None:
        return set()
    strings: list[tuple[str, set[int]]] | None = getattr(tree, "_impacta_said", None)
    if strings is None:
        strings = [
            (node.value, lines)
            for node, lines in _placed(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        ]
        tree._impacta_said = strings  # type: ignore[attr-defined]
    listing = _listing_lines(tree) if lists else set()
    saying = [lines for string, lines in strings if said.is_in(string)]
    if listing is None or not all(saying):
        return None
    return listing.union(*saying)


def _listing_lines(tree: ast.Module) -> set[int] | None:
    """The lines inside functions that go through all a class has; None when one is outside."""
    if not hasattr(tree, "_impacta_listing"):
        listing = _MemberLists(tree)
        found = [lines for node, lines in _placed(tree) if listing(node)]
        tree._impacta_listing = set().union(*found) if all(found) else None  # type: ignore[attr-defined]
    lines: set[int] | None = tree._impacta_listing  # type: ignore[attr-defined]
    return None if lines is None else set(lines)


def _placed(tree: ast.Module) -> Iterator[tuple[ast.AST, set[int]]]:
    """The nodes of a file but its docstrings and ``__all__``, each with its line and its
    statement's when it stands in a function, or with none."""
    pending: list[tuple[ast.AST, int]] = [(tree, 0)]  # and its statement's line
    while pending:
        node, statement = pending.pop()
        yield node, {statement, getattr(node, "lineno", statement)} if statement else set()
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.Expr) and isinstance(child.value, ast.Constant):
                continue
            if isinstance(child, ast.Assign) and "__all__" in {last_name(x) for x in child.targets}:
                continue
            inside = statement or isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            if inside and isinstance(child, ast.stmt):
                pending.append((child, child.lineno))
            else:
                pending.append((child, statement))


def _is_special(name: str) -> bool:
    """``__eq__``, or an enumeration's ``_missing_``: called without being named."""
    return name.startswith("_") and name.endswith("_")


def _body_of(function: ast.FunctionDef | ast.AsyncFunctionDef) -> set[int]:
    return set(range(function.body[0].lineno, (function.end_lineno or 0) + 1))


def _called_at_import(source: str, lines: set[int]) -> tuple[set[str], set[str]]:
    """Functions and methods with a changed body line that runs at import time.

    The lines given are those seen running at import, so the function was
    called then. Functions as names, methods as attributes and as their class.
    """
    try:
        tree = parse(source)
    except SyntaxError:
        return set(), set()

    def touched(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
        body = function.body
        if not runs_anything(body):
            return False  # an overload's "..." on the line that defines it: that one ran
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
                    # Whoever makes an object of the class, on import, only names the class.
                    names.add(node.name)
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
    names = bindings.names | {owner for owner, _ in bindings.values}
    if any(_is_hook(name) for name in names):
        return None
    # An edited helper or fixture body rebinds its name, whether the edit added
    # lines to it (seen in the new file) or only removed some (seen in the old).
    # So does an edited method the name of its class: the file may make an object
    # of a helper class when it is imported, before any test runs.
    for tree, lines in ((new_tree, new[1]), (old_tree, old[1])):
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                helper = not is_test_class(node)
            elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                helper = not node.name.startswith("test")
            else:
                continue
            if helper and set(range(node.lineno, (node.end_lineno or node.lineno) + 1)) & lines:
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
