"""Follow a new release number to the code that can tell it from the old one.

Every release changes ``__version__ = "1.4.0"``, and much of a project may run
a line that reads it: a header sent with each request, the name given to a
tracer. Such a line hands the number on and does the same with any other. What
can come out different is a test that reads the number or says the old one,
and the code that looks into it: compares it, splits it, takes a part of it.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field

from impacta.bindings import Matcher, Untraceable, _root_name
from impacta.calling import Function, functions, last_name
from impacta.import_time import MAX_ROUNDS, ImportTimeTracer, TracedChange, _State
from impacta.outlines import Outline
from impacta.parsing import definitions, parse

_NAMES = frozenset({"version", "release", "version_info", "version_tuple"})
_NUMBER = re.compile(
    r"v?\d+(\.\d+)+([.\-_]?(a|b|c|rc|alpha|beta|pre|post|dev)[.\-_]?\d*)*(\+[\w.]+)?", re.IGNORECASE
)


def new_release(before: str, after: str) -> dict[str, str] | None:
    """The release numbers a file sets, with the old ones, if nothing else in it changed."""
    try:
        old, new = parse(before), parse(after)
    except SyntaxError:
        return None
    old_numbers, new_numbers = _numbers(old), _numbers(new)
    if not old_numbers or old_numbers.keys() != new_numbers.keys():
        return None
    if _apart_from(old, old_numbers) != _apart_from(new, new_numbers):
        return None
    changed = {
        name: _spelled(value)
        for name, value in old_numbers.items()
        if ast.dump(value) != ast.dump(new_numbers[name])
    }
    return changed or None


def _numbers(tree: ast.Module) -> dict[str, ast.expr]:
    found: dict[str, ast.expr] = {}
    for statement in tree.body:
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
            target: ast.expr = statement.targets[0]
        elif isinstance(statement, ast.AnnAssign):
            target = statement.target
        else:
            continue
        value = statement.value
        if not isinstance(target, ast.Name) or target.id.strip("_").lower() not in _NAMES:
            continue
        if value is not None and _is_number(value):
            if target.id in found:
                return {}  # set twice: which one counts is not known
            found[target.id] = value
    return found


def _is_number(value: ast.expr) -> bool:
    if isinstance(value, ast.Tuple):
        parts = [x.value for x in value.elts if isinstance(x, ast.Constant)]
        return len(parts) == len(value.elts) > 1 and isinstance(parts[0], int)
    text = value.value if isinstance(value, ast.Constant) else None
    return isinstance(text, str) and _NUMBER.fullmatch(text) is not None


def _spelled(value: ast.expr) -> str:
    if isinstance(value, ast.Tuple):
        parts = [x.value for x in value.elts if isinstance(x, ast.Constant)]
        return ".".join(str(part) for part in parts[:3])
    return str(value.value) if isinstance(value, ast.Constant) else ""


def _apart_from(tree: ast.Module, numbers: dict[str, ast.expr]) -> str:
    """What a file says beside its release numbers."""
    places = {id(value) for value in numbers.values()}
    said = []
    for statement in tree.body:
        value = getattr(statement, "value", None)
        if value is not None and id(value) in places:
            target = statement.targets[0] if isinstance(statement, ast.Assign) else None
            said.append(ast.dump(target or statement.target))  # type: ignore[attr-defined]
        else:
            said.append(ast.dump(statement))
    return "\n".join(said)


@dataclass
class _Passing:
    """What some code does with a value that it may only be handing on."""

    reads: Callable[[ast.expr], bool]
    names: set[str]  # its own names for the value, or for text made with it
    looks: set[int] = field(default_factory=set)  # lines where the value makes a difference
    stored: set[str] = field(default_factory=set)  # members of an object it is put in
    gives: bool = False  # it returns the value
    gives_holder: bool = False  # it returns something with the value in it
    handed: set[tuple[str, int | str]] = field(default_factory=set)  # function, which argument
    defaults: set[tuple[int, str]] = field(default_factory=set)  # line of a function, parameter
    read: set[int] = field(default_factory=set)  # every line that reads it from outside
    _parents: dict[int, ast.AST] = field(default_factory=dict)

    def go(self, nodes: Iterable[ast.AST], *, inside: bool) -> _Passing:
        """Read the code: a function's body, or what runs on import (not ``inside``)."""
        reading: list[ast.expr] = []
        pending = list(nodes)
        while pending:
            node = pending.pop()
            if isinstance(node, ast.Name | ast.Attribute) and isinstance(node.ctx, ast.Load):
                reading.append(node)
            for child in _children(node, inside=inside):
                self._parents[id(child)] = node
                pending.append(child)
        known = -1
        while known != len(self.names):
            known = len(self.names)
            for node in reading:
                if self.reads(node):
                    self.read |= self._lines(node)
                elif not isinstance(node, ast.Name) or node.id not in self.names:
                    continue
                self._climb(node)
        return self

    def _climb(self, node: ast.expr) -> None:
        """From where the value is read to what the statement does with it.

        What comes out of a call outside the project that was given the value (a
        tracer, a response) holds it, as a list does: that is as far as it goes.
        """
        child: ast.AST = node
        called = False  # it went through a call: what comes out may be false, or empty
        held = False  # it is in something else
        while (parent := self._parents.get(id(child))) is not None:
            if isinstance(parent, ast.stmt):
                self._in_statement(parent, child, called=called, held=held)
                return
            if isinstance(parent, ast.Call):
                if child is not parent.func:
                    if not held:
                        self._hand(parent, child)
                    held = last_name(parent.func) not in _DERIVING
                called = True
            elif isinstance(parent, ast.Compare):
                if not all(isinstance(op, ast.Is | ast.IsNot) for op in parent.ops):
                    self._look(child)
                return
            elif isinstance(parent, ast.Attribute | ast.Subscript):
                if not held or not isinstance(child, ast.Call):
                    self._look(child)
                return
            elif isinstance(parent, ast.NamedExpr):
                if not held:
                    self._keep(parent.target)
            elif isinstance(parent, ast.IfExp) and child is parent.test:
                if called:
                    self._look(child)
                return
            elif isinstance(parent, ast.BoolOp):
                if called:
                    self._look(child)
            elif isinstance(parent, ast.Yield | ast.YieldFrom):
                self.gives, self.gives_holder = self.gives or not held, True
            elif isinstance(parent, ast.withitem):
                return
            elif isinstance(parent, ast.arguments):
                self._as_default(parent, child)
                return
            elif isinstance(parent, _HOLDERS):
                held = True
            elif not isinstance(parent, _PASSING):
                self._look(child)
                return
            child = parent

    def _in_statement(
        self, statement: ast.stmt, child: ast.AST, *, called: bool, held: bool
    ) -> None:
        if isinstance(statement, ast.Assign | ast.AnnAssign | ast.AugAssign):
            if child is statement.value and not held:
                targets = (
                    statement.targets if isinstance(statement, ast.Assign) else [statement.target]
                )
                for target in targets:
                    self._keep(target)
        elif isinstance(statement, ast.Return):
            self.gives, self.gives_holder = self.gives or not held, True
        elif isinstance(statement, ast.If | ast.While | ast.Assert):
            if called and child is statement.test:
                self._look(child)
        elif isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
            pass  # given to a decorator, or an annotation
        elif not isinstance(statement, ast.Expr | ast.Raise):
            self._look(child)

    def _keep(self, target: ast.expr) -> None:
        """Follow the value under the name it is given; not into an item of something."""
        if isinstance(target, ast.Name):
            self.names.add(target.id)
        elif isinstance(target, ast.Attribute):
            self.stored.add(target.attr)
        elif isinstance(target, ast.Tuple | ast.List):
            for element in target.elts:
                self._keep(element.value if isinstance(element, ast.Starred) else element)

    def _hand(self, call: ast.Call, given: ast.AST) -> None:
        place: int | str = "*"
        if isinstance(given, ast.keyword):
            place = given.arg or "*"
        elif not any(isinstance(x, ast.Starred) for x in call.args):
            place = next(i for i, x in enumerate(call.args) if x is given)
        if name := last_name(call.func):
            self.handed.add((name, place))

    def _as_default(self, arguments: ast.arguments, child: ast.AST) -> None:
        function = self._parents.get(id(arguments))
        positional = [*arguments.posonlyargs, *arguments.args]
        pairs = [
            *zip(reversed(positional), reversed(arguments.defaults), strict=False),
            *zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True),
        ]
        for argument, default in pairs:
            if default is child:
                if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                    self.defaults.add((function.lineno, argument.arg))
                self.names.add(argument.arg)

    def _look(self, node: ast.AST) -> None:
        self.looks |= self._lines(node)

    def _lines(self, node: ast.AST) -> set[int]:
        """The lines of a node, and the first of the statement it is in."""
        first = getattr(node, "lineno", 0)
        lines = set(range(first, (getattr(node, "end_lineno", None) or first) + 1))
        while not isinstance(node, ast.stmt) and id(node) in self._parents:
            node = self._parents[id(node)]
        if isinstance(node, ast.stmt):
            lines.add(node.lineno)
        return lines - {0}


# Expressions that give back a value, or text made with it, and do not look into it.
_PASSING = (ast.BinOp, ast.FormattedValue, ast.JoinedStr, ast.IfExp, ast.keyword, ast.Await)
# Expressions that put it with others.
_HOLDERS = (
    *(ast.Dict, ast.List, ast.Tuple, ast.Set, ast.Starred),
    *(ast.ListComp, ast.DictComp, ast.SetComp, ast.GeneratorExp),
)
# Calls that make text or a number of it, or read what it says.
_DERIVING = frozenset(
    {
        *("str", "repr", "format", "join", "strip", "lstrip", "rstrip", "replace", "sub"),
        *("lower", "upper", "encode", "escape", "quote", "removeprefix", "removesuffix"),
        *("int", "float", "tuple", "list", "map", "len", "sorted", "split", "partition"),
        *("parse", "parse_version", "Version", "StrictVersion", "LooseVersion"),
        *("match", "search", "fullmatch", "findall", "literal_eval"),
    }
)


def _children(node: ast.AST, *, inside: bool) -> Iterator[ast.AST]:
    """The parts of a node; on import, not the bodies of functions and classes."""
    skipped: list[ast.stmt] = []
    if not inside and isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        skipped = node.body
    for child in ast.iter_child_nodes(node):
        if not any(child is statement for statement in skipped):
            yield child


def _bound_in(function: Function) -> set[str]:
    """The names a function gives a value of its own: not the ones of the module."""
    bound = {a.arg for a in ast.walk(function.args) if isinstance(a, ast.arg)}
    outside: set[str] = set()
    for node in ast.walk(function):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            bound.add(node.id)
        elif isinstance(node, ast.Global):
            outside.update(node.names)
    return bound - outside


@dataclass
class _Search:
    """How far a release number was followed."""

    values: _State  # the names that are the number, or text made with it on import
    named: _State  # those, and the functions that return one
    holders: _State = field(default_factory=_State)  # functions returning it in something
    parameters: dict[tuple[str, int], set[str]] = field(default_factory=dict)  # given one
    looks: dict[str, set[int]] = field(default_factory=dict)
    reads: dict[str, set[int]] = field(default_factory=dict)  # every line reading one
    keeping: bool = False  # a function that returns one keeps it for the next call

    def size(self) -> tuple[int, ...]:
        states = (self.values, self.named, self.holders)
        given = sum(len(names) for names in self.parameters.values())
        return (*(state.size() for state in states), given)


class ReleaseTracer(ImportTimeTracer):
    """Finds who can tell a release number from the one before."""

    def trace_release(self, changed: dict[str, dict[str, str]]) -> TracedChange:
        """The tests that see the numbers of some modules change, given the old ones.

        Raises ``Untraceable`` when code run on import looks into one.
        """
        search = _Search(
            values=_State({module: set(numbers) for module, numbers in changed.items()}),
            named=_State({module: set(numbers) for module, numbers in changed.items()}),
        )
        for _ in range(MAX_ROUNDS):
            before = search.size()
            for module in sorted(self.graph.modules):
                self._through(module, search)
            if search.size() == before:
                break
        else:
            raise Untraceable("the release number keeps spreading")
        traced = TracedChange()
        for path, lines in search.looks.items():
            if lines & self.store.import_time_lines(path):
                raise Untraceable(f"{path} looks into the release number on import")
            traced.lines[path] = lines
            for nodeid in self.store.tests_covering(path, lines):
                traced.add(nodeid, f"runs {path}, which looks into the release number")
        shown = ", ".join(sorted({name for numbers in changed.values() for name in numbers}))
        for nodeid in self._naming(search.values):
            traced.add(nodeid, f"reads the release number ({shown}), which changed")
        for module, names in search.named.names.items():
            search.holders.add(module, names)
        search.holders.attributes |= search.named.attributes
        ran: set[str] = set()
        for path, lines in search.reads.items():
            ran.update(self.store.tests_covering(path, lines))
        for nodeid in self._naming(search.holders).keys() - traced.tests.keys():
            # What a function returns is new only to who ran the line reading the number.
            cases = {n for n in ran if n == nodeid or n.startswith((f"{nodeid}::", f"{nodeid}["))}
            for case in [nodeid] if search.keeping else cases:
                traced.add(case, f"is given the release number ({shown}), which changed")
        for old in {old for numbers in changed.values() for old in numbers.values()}:
            self._saying(old, traced)
        return traced

    def _naming(self, state: _State) -> dict[str, list[str]]:
        """The tests that read one of some names of the library."""
        found = TracedChange()
        own = _State({m: set(n) for m, n in state.names.items()}, set(state.attributes))
        self._test_files("", own, "", found)
        return found.tests

    def _visible(
        self, outline: Outline, module: str, state: _State, *, tests: bool = False
    ) -> tuple[Matcher, set[str]]:
        matcher, imported = super()._visible(outline, module, state, tests=tests)
        matcher.attributes |= state.attributes  # of whatever object the number was put in
        matcher.spelled = True
        return matcher, imported

    def _through(self, module: str, search: _Search) -> None:
        """Follow the number through one module of the library."""
        outline = self._source_outline(module)
        for state in (search.values, search.holders):
            state.add(module, self._visible(outline, module, state)[1])
        matcher, imported = self._visible(outline, module, search.named)
        search.named.add(module, imported)
        given = {line: names for (m, line), names in search.parameters.items() if m == module}
        if not given and not matcher.may_match_reads(outline.reads):
            return
        tree = self._source_tree(module)
        path = str(self.graph.modules[module].path)

        def reads(node: ast.expr, own: Iterable[str] = ()) -> bool:
            if isinstance(node, ast.Name):
                return node.id in matcher.names and node.id not in own
            if not isinstance(node, ast.Attribute):
                return False
            if node.attr in matcher.attributes:
                return True
            return node.attr in matcher.module_attributes and _root_name(node) in matcher.modules

        blocks: list[tuple[list[ast.stmt], str | None]] = [(tree.body, None)]
        blocks += [(n.body, n.name) for n in definitions(tree) if isinstance(n, ast.ClassDef)]
        for body, owner in blocks:
            passing = _Passing(reads, set()).go(body, inside=False)
            if passing.looks:
                raise Untraceable(f"{path} looks into the release number on import")
            for state in (search.values, search.named):
                if owner is None:
                    state.add(module, passing.names)
                else:
                    state.attributes |= passing.names
            self._note(module, passing, search)
        kept = {keeper.name for keeper in outline.keepers}
        for function, owner in functions(tree):
            own = _bound_in(function)
            passing = _Passing(
                lambda node, own=own: reads(node, own),  # type: ignore[misc]
                set(given.get(function.lineno, ())),
            ).go(function.body, inside=True)
            self._note(module, passing, search)
            if passing.looks:
                search.looks.setdefault(path, set()).update(passing.looks)
            if passing.read:
                search.reads.setdefault(path, set()).update(passing.read)
            if not passing.gives_holder:
                continue
            search.keeping = search.keeping or function.name in kept
            state = search.named if passing.gives else search.holders
            if owner is None:
                state.add(module, {function.name})
            elif passing.gives:
                state.attributes.add(function.name)

    def _note(self, module: str, passing: _Passing, search: _Search) -> None:
        for state in (search.values, search.named):
            state.attributes |= passing.stored
        for line, name in passing.defaults:
            search.parameters.setdefault((module, line), set()).add(name)
        for name, place in passing.handed:
            self._given(name, place, search)

    def _given(self, name: str, place: int | str, search: _Search) -> None:
        """Follow the number into the functions of the library that go by a name."""
        for module, info in self.graph.modules.items():
            source = self.read_source(str(info.path)) or ""
            if f"def {name}" not in source and f"class {name}" not in source:
                continue
            tree = self._source_tree(module)
            found = [(node, owner) for node, owner in functions(tree) if node.name == name]
            for node in definitions(tree):
                if isinstance(node, ast.ClassDef) and node.name == name:
                    made = [m for m, owner in functions(tree) if owner == name]
                    made = [m for m in made if m.name in ("__init__", "__new__")]
                    if made:
                        found += [(m, name) for m in made]
                    elif isinstance(place, str) and place != "*":
                        search.values.attributes.add(place)  # a field of a data class
                        search.named.attributes.add(place)
                    else:
                        raise Untraceable(f"{name}() is given the release number")
            for function, owner in found:
                parameter = _parameter(function, place, method=owner is not None)
                if parameter:
                    search.parameters.setdefault((module, function.lineno), set()).add(parameter)
                elif parameter is None:  # among others, in *args or **kwargs
                    first = function.body[0].lineno
                    lines = range(first, (function.end_lineno or first) + 1)
                    search.looks.setdefault(str(info.path), set()).update(lines)

    def _saying(self, old: str, traced: TracedChange) -> None:
        """The tests whose code, or a file they read, says the old number."""
        for file in self.test_files:
            if old in (self.read_current(str(file)) or ""):
                traced.add(str(file), f"says {old}, the release number before")
        for path in self.store.files_read():
            if not path.endswith(".py") and old in (self.read_current(path) or ""):
                for nodeid in self.store.tests_reading(path):
                    traced.add(nodeid, f"reads {path}, which says {old}, the release number before")


def _parameter(function: Function, place: int | str, *, method: bool) -> str | None:
    """The parameter an argument goes to; "" if it takes none such, None if it cannot be told."""
    args = function.args
    positional = [a.arg for a in (*args.posonlyargs, *args.args)]
    if isinstance(place, int):
        static = any(last_name(d) == "staticmethod" for d in function.decorator_list)
        if method and not static:
            place += 1
        if place < len(positional):
            return positional[place]
        return None if args.vararg else ""
    if place == "*":
        return None
    if place in positional or place in {a.arg for a in args.kwonlyargs}:
        return place
    return None if args.kwarg else ""
