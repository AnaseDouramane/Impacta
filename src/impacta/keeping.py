"""Values that outlive the test that made them: caches, lazy globals, singletons.

The first test to ask for one runs the code that makes it; the next ones get
the value it left, and run none of that code. The coverage map ties a change
there to the first test only. A keeper is the function that keeps such a
value. When changed code goes into making it, every test the value reaches
sees the change.
"""

from __future__ import annotations

import ast
import builtins
from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import dataclass

from impacta.bindings import modifications
from impacta.calling import (
    Function,
    Uses,
    bits,
    class_bases,
    functions,
    last_name,
    local_names,
    uses_in,
    uses_of,
)

_BUILTINS = frozenset(dir(builtins))

CALLS = "calls"  # a cached function: one value for whoever calls it
MEMBER = "member"  # a cached method or property: one value for each object
STATE = "state"  # a function that fills a global, a class or an object the first time
LACKING = "lacking"  # a __getattr__ that sets what the object lacked: it is not asked again

# Calls that say what is in a file, and those that only say which files there are.
FILE_READERS = frozenset(
    {
        "open",
        "read",
        "read_text",
        "read_bytes",
        "read_csv",
        "readlines",
        "load",
        "get_data",
        "get_source",
        "getsource",
        "files",
        "scandir",
        "stat",
        "getsize",
        "getmtime",
        "connect",
    }
)
FILE_FINDERS = frozenset(
    {
        "iterdir",
        "listdir",
        "glob",
        "iglob",
        "rglob",
        "walk",
        "walk_packages",
        "iter_modules",
        "exists",
        "is_file",
        "is_dir",
        "isfile",
        "isdir",
    }
)
# Calls that start a program, which may read files too. ``run`` and ``call`` are
# names of many other things: they count when they come from outside the project.
PROGRAM_STARTERS = frozenset(
    {
        "Popen",
        "check_output",
        "check_call",
        "getoutput",
        "getstatusoutput",
        "create_subprocess_exec",
        "create_subprocess_shell",
        "popen",
        "system",
    }
)
PROGRAM_RUNNERS = frozenset({"run", "call"})
# Beside any name with "cache" or "memo" in it.
_KEEPING_DECORATORS = {"singleton", "once", "run_once", "reify", "lazy", "lazyproperty"}
_KEEPING_DECORATORS |= {"lazy_property", "lazyattribute", "lazy_attribute"}


@dataclass(frozen=True)
class Keeper:
    """A function that keeps the value it makes, and where."""

    kind: str
    owner: str | None  # its class
    name: str
    first: int  # the first line of its body
    last: int
    stores: int  # the lines run when the value is made, not when it is kept, as bits
    decides: int  # every line that has a say in the value
    state: frozenset[str] = frozenset()  # module names holding the value
    many: bool = False  # it keeps several values: a test can make one and be given another
    in_object: bool = False  # it keeps them in the object it is a method of

    @property
    def bits(self) -> int:
        return bits(self.first, self.last)


def keepers(tree: ast.Module) -> list[Keeper]:
    """The keepers a file defines."""
    return list(_keepers(tree))


def made_with(tree: ast.Module, keeper: Keeper) -> Uses:
    """What the value a keeper of the file keeps is made with."""
    for node, owner in functions(tree):
        if node.body[0].lineno == keeper.first:
            if keeper.kind != STATE:
                return uses_of(node)
            kept = _lazy(node, owner, class_bases(tree).get(owner or "", ()))
            return kept[1]() if kept is not None else {}
    return {}


def _keepers(tree: ast.Module) -> Iterator[Keeper]:
    plain = {}
    bases = class_bases(tree)
    for node, owner in functions(tree):
        if owner is None:
            plain[node.name] = node
        if any(_keeps(last_name(decorator)) for decorator in node.decorator_list):
            yield _cached(node, owner, node.name)
            continue
        kept = _lazy(node, owner, bases.get(owner or "", ()))
        if kept is not None:
            yield kept[0]
    for statement in tree.body:  # parse = lru_cache(maxsize=None)(_parse)
        if not (isinstance(statement, ast.Assign) and isinstance(statement.value, ast.Call)):
            continue
        given = statement.value.args
        wrapped = plain.get(last_name(given[0])) if given else None
        if wrapped is None or not _keeps(last_name(statement.value.func)):
            continue
        for target in statement.targets:
            if isinstance(target, ast.Name):
                yield _cached(wrapped, None, target.id)


def _cached(node: Function, owner: str | None, name: str) -> Keeper:
    first = node.body[0].lineno
    last = node.end_lineno or first
    lines = bits(first, last)
    # A property is kept in the object; what a function was given includes the object.
    decorators = {last_name(decorator).lower() for decorator in node.decorator_list}
    member = owner is not None and any(
        _keeps(d) and ("propert" in d or d in ("reify", "lazy", "lazyattribute", "lazy_attribute"))
        for d in decorators
    )
    in_object = member or (
        owner is not None and not decorators & {"lru_cache", "cache", "classmethod", "staticmethod"}
    )
    kind = MEMBER if member else CALLS
    return Keeper(kind, owner, name, first, last, lines, lines, many=True, in_object=in_object)


@dataclass
class _Stored:
    """A value a function stores outside itself."""

    statement: ast.stmt | ast.expr
    name: str  # what it is stored in: a global, self
    member: str | None  # in which member of it
    values: list[ast.expr]
    item: bool = False


def _lazy(
    function: Function, owner: str | None, bases: Collection[str]
) -> tuple[Keeper, Callable[[], Uses]] | None:
    """What a function stores outside itself, when it makes the value by calling something.

    With what the value is made with, worked out only when asked for. ``bases``
    are those of its class.
    """
    changed = modifications(function)
    by_name = {id(node): one for node in ast.walk(function) if (one := _set_by_name(node))}
    changed |= {(name, None) for name, _, _ in by_name.values() if name in ("self", "cls")}
    if not changed:
        return None
    parameters = {a.arg for a in ast.walk(function.args) if isinstance(a, ast.arg)}
    # What outlives the call: a global, a default value made once (cache={}), the
    # object or the class. Not what the caller gave.
    kept_in_default = parameters & _mutable_defaults(function)
    own = parameters & {"self", "cls"}
    lost = (parameters | {"self", "cls"}) - kept_in_default - own
    lost |= _BUILTINS | _inner_names(function)  # list.append(items, item)
    outside = {name for name, _ in changed} - lost
    shared = {name for name in outside if (name, None) in changed} - {"self", "cls"}
    given: dict[str, list[ast.expr]] = {}  # local name -> what it is given
    tests: list[ast.expr] = []
    stored: list[_Stored] = []

    def give(target: ast.expr, value: ast.expr, statement: ast.stmt | ast.expr) -> None:
        name, plain, item = _root(target)
        if name is None:
            return
        if name in outside and (not plain or name in shared):
            stored.append(_Stored(statement, name, _member(target), [value], item))
        else:
            given.setdefault(name, []).append(value)

    for node in ast.walk(function):
        if isinstance(node, ast.Assign | ast.AnnAssign | ast.AugAssign | ast.NamedExpr):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                for single in target.elts if isinstance(target, ast.Tuple | ast.List) else [target]:
                    if node.value is not None:
                        give(single, node.value, node)
        elif isinstance(node, ast.For | ast.AsyncFor | ast.comprehension):
            give(node.target, node.iter, node.iter)
        elif isinstance(node, ast.withitem) and node.optional_vars is not None:
            give(node.optional_vars, node.context_expr, node.context_expr)
        elif isinstance(node, ast.If | ast.IfExp | ast.While):
            tests.append(node.test)
        elif isinstance(node, ast.BoolOp):  # self._value or make()
            tests += node.values[:-1]
        elif isinstance(node, ast.Try):  # try: return self._value; except AttributeError: ...
            tests += [s.value for s in node.body if isinstance(s, ast.Return) and s.value]
        elif isinstance(node, ast.Call) and (node.args or node.keywords):
            arguments = [*node.args, *(keyword.value for keyword in node.keywords)]
            if id(node) in by_name:  # setattr(self, name, make())
                holder, member, value = by_name[id(node)]
                if holder in outside:
                    stored.append(_Stored(node, holder, member, [value], item=member is None))
            elif _is_inherited(node, bases):
                continue  # Cache.pop(self, key) is super().pop(key), and fills no Cache
            elif isinstance(node.func, ast.Attribute):  # items.append(make())
                name, _, _ = _root(node.func)
                if name in outside:
                    held = _member(node.func.value)
                    stored.append(_Stored(node, name, held, arguments, item=True))
                elif name is not None:
                    given.setdefault(name, []).append(node)
            for argument in arguments:  # fill(items)
                if isinstance(argument, ast.Name):
                    given.setdefault(argument.id, []).append(node)
    # An object keeps a value when the function asks whether what it stores is there yet.
    asked = _asked(tests, given)
    makes = function.name in ("__init__", "__post_init__")
    keeps = not makes and any(store.member in asked for store in stored)
    # Python asks __getattr__ only for what the object has not got yet.
    lacking = owner is not None and function.name == "__getattr__"
    keeps = keeps or (lacking and any(store.name == "self" for store in stored))
    values: list[ast.expr] = []
    lines = 0
    many = False
    names = set()
    for store in stored:
        if store.name not in shared and not keeps:
            continue
        flows = _flow(store.values, given)
        if not any(isinstance(n, ast.Call | ast.Await) for f in flows for n in ast.walk(f)):
            continue  # a counter, a flag, an argument: nothing is made here
        values += flows
        lines |= _lines(store.statement)
        many = many or store.item
        names.add(store.name)
    if not lines:
        return None
    # A test on the way to the value has a say in it too.
    values = _distinct([*values, *_flow(tests, given)])
    first = function.body[0].lineno
    decides = lines
    for value in values:
        decides |= _lines(value)
    keeper = Keeper(
        LACKING if lacking and names == {"self"} else STATE,
        owner,
        function.name,
        first,
        function.end_lineno or first,
        lines,
        decides,
        state=frozenset(names & shared - parameters),
        many=many,
        in_object=names == {"self"},
    )

    def uses() -> Uses:
        return uses_in([ast.copy_location(ast.Expr(v), v) for v in values], local_names(function))

    return keeper, uses


def _is_inherited(call: ast.Call, bases: Collection[str]) -> bool:
    """Whether a call is of a method of a base class, on the object itself."""
    given = call.args[0] if call.args else None
    return (
        isinstance(call.func, ast.Attribute)
        and isinstance(given, ast.Name)
        and given.id in ("self", "cls")
        and last_name(call.func.value) in bases
    )


def _set_by_name(node: ast.AST) -> tuple[str, str | None, ast.expr] | None:
    """What ``setattr`` sets: on which name, which member (None: any), and the value.

    ``object.__setattr__(self, "total", ...)`` is how a frozen object does it.
    """
    if not isinstance(node, ast.Call) or node.keywords:
        return None
    called, args = node.func, node.args
    if isinstance(called, ast.Attribute) and called.attr == "__setattr__" and len(args) == 2:
        args = [called.value, *args]  # super().__setattr__(name, value), self.__setattr__(...)
        if isinstance(called.value, ast.Call) and last_name(called.value) == "super":
            args[0] = ast.Name("self")
    elif last_name(called) not in ("setattr", "__setattr__") or isinstance(called, ast.Call):
        return None
    if len(args) != 3 or not isinstance(args[0], ast.Name):
        return None
    member = args[1].value if isinstance(args[1], ast.Constant) else None
    return args[0].id, member if isinstance(member, str) else None, args[2]


def _inner_names(function: Function) -> set[str]:
    """What is defined inside a function: other functions, their parameters, classes, imports."""
    found: set[str] = set()
    outside: set[str] = set()
    for node in ast.walk(function):
        if node is function or node is function.args:
            continue
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            found.add(node.name)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            found |= {a.arg for a in ast.walk(node.args) if isinstance(a, ast.arg)}
        elif isinstance(node, ast.Import | ast.ImportFrom):
            found |= {alias.asname or alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.Global):
            outside.update(node.names)
    return found - outside - {"self", "cls"}


def _mutable_defaults(function: Function) -> set[str]:
    """The parameters whose default is made once, and can be filled by every call."""
    args = function.args
    positional = [*args.posonlyargs, *args.args]
    defaults = zip(reversed(positional), reversed(args.defaults), strict=False)
    keywords = zip(args.kwonlyargs, args.kw_defaults, strict=True)
    mutable = ast.Dict | ast.List | ast.Set | ast.Call
    return {a.arg for a, default in (*defaults, *keywords) if isinstance(default, mutable)}


def _asked(tests: list[ast.expr], given: Mapping[str, list[ast.expr]]) -> set[str]:
    """The members whose presence some tests check: is the value there yet?

    ``if self._value is None``, ``if key not in self._values``, ``if not
    self._ready``, ``if len(self._items) == 0``, ``if hasattr(self, "_value")``.
    """
    names: set[str] = set()
    pending = list(tests)
    seen: set[str] = set()
    while pending:
        test = pending.pop()
        if isinstance(test, ast.UnaryOp):
            pending.append(test.operand)
        elif isinstance(test, ast.BoolOp):
            pending += test.values
        elif isinstance(test, ast.NamedExpr):
            pending.append(test.value)
        elif isinstance(test, ast.Compare):
            empty = isinstance(test.comparators[-1], ast.Constant)  # len(self._items) == 0
            if empty or not isinstance(test.ops[0], ast.Eq | ast.NotEq | ast.Lt | ast.Gt):
                pending += [test.left, *test.comparators]
        elif isinstance(test, ast.Name):
            if test.id not in seen:
                seen.add(test.id)
                pending += given.get(test.id, [])
        elif isinstance(test, ast.Subscript):
            pending.append(test.value)
        elif isinstance(test, ast.Attribute):
            names.add(_member(test) or test.attr)
        elif isinstance(test, ast.Call):
            called = last_name(test.func)
            if called in ("hasattr", "getattr") and len(test.args) > 1:
                if isinstance(test.args[1], ast.Constant):
                    names.add(str(test.args[1].value))
            elif called in ("len", "bool"):
                pending += test.args
            elif called == "get" and isinstance(test.func, ast.Attribute):
                pending.append(test.func.value)
    return names


def _lines(node: ast.stmt | ast.expr) -> int:
    return bits(node.lineno, node.end_lineno or node.lineno)


def _root(target: ast.expr) -> tuple[str | None, bool, bool]:
    """The name a target starts from, whether it is just that name, and whether an item of it."""
    plain, indexed = True, False
    while isinstance(target, ast.Attribute | ast.Subscript | ast.Starred):
        indexed = indexed or isinstance(target, ast.Subscript)
        plain = plain and isinstance(target, ast.Starred)
        target = target.value
    return (target.id if isinstance(target, ast.Name) else None), plain, indexed


def _member(target: ast.expr) -> str | None:
    """The first member a target goes through: ``_items`` in ``self._items[key]``."""
    member = None
    while isinstance(target, ast.Attribute | ast.Subscript | ast.Starred):
        if isinstance(target, ast.Attribute):
            member = target.attr
        target = target.value
    return member


def _flow(values: list[ast.expr], sources: Mapping[str, list[ast.expr]]) -> list[ast.expr]:
    """``values``, with the expressions behind the local names they are made of."""
    found = list(values)
    read: set[int] = set()
    seen: set[str] = set()
    for value in found:  # grows while it is read
        if id(value) in read:
            continue
        read.add(id(value))
        for node in ast.walk(value):
            if isinstance(node, ast.Name) and node.id not in seen:
                seen.add(node.id)
                found += sources.get(node.id, [])
    return _distinct(found)


def _distinct(nodes: list[ast.expr]) -> list[ast.expr]:
    return list({id(node): node for node in nodes}.values())


def _keeps(decorator: str) -> bool:
    lowered = decorator.lower()
    return "cache" in lowered or "memo" in lowered or lowered in _KEEPING_DECORATORS
