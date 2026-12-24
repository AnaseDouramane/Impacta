"""Which functions of a project some code calls, as far as its names tell.

Only the run knows everything: which class the object behind a parameter has,
what ``getattr`` returns. Following every method called so would lead anywhere
in a large project, so what is followed is what the code says: imported names,
methods of ``self``, classes, objects seen made from one, and methods that only
one family of classes has.
"""

from __future__ import annotations

import ast
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field

from impacta.parsing import definitions, parse

Function = ast.FunctionDef | ast.AsyncFunctionDef

NEW_OBJECT = frozenset({"__init__", "__new__", "__post_init__", "__attrs_post_init__"})
_SCOPES = ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef
_SCOPES |= ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp
_OPERATORS = {
    **{ast.Add: "add", ast.Sub: "sub", ast.Mult: "mul", ast.MatMult: "matmul"},
    **{ast.Div: "truediv", ast.FloorDiv: "floordiv", ast.Mod: "mod", ast.Pow: "pow"},
    **{ast.LShift: "lshift", ast.RShift: "rshift", ast.BitOr: "or", ast.BitAnd: "and"},
    ast.BitXor: "xor",
}
# Methods of Python's own values: ``items.get`` is one of these, not of the project.
_COMMON = frozenset(
    name
    for kind in (dict, list, set, str, bytes, tuple, int, float, BaseException)
    for name in dir(kind)
)

ANY = "*"  # the member of getattr(self, name)


@dataclass(frozen=True)
class Use:
    """Something code uses: a bare name, or a member of something.

    ``holder`` is what the member is taken from: ``tool`` in ``self.tool.run``,
    a class in ``Tool().run``. ``root`` is where the whole begins, and
    ``direct`` when that is the holder too.
    """

    name: str
    member: bool = False
    holder: str = ""
    root: str = ""
    direct: bool = False


Uses = dict[Use, int]  # with the lines, as bits: 0 when it runs on import


@dataclass(frozen=True)
class Part:
    """A function of a file; one inside another belongs to it."""

    owner: str | None  # its class
    name: str
    first: int  # the first line of its body
    last: int

    @property
    def bits(self) -> int:
        return bits(self.first, self.last)


@dataclass
class Summary:
    """What the search needs of a file it does not have to read again."""

    parts: tuple[Part, ...] = ()
    bases: dict[str, tuple[str, ...]] = field(default_factory=dict)  # its classes
    # The names it gives objects, with what makes them: tool = Tool(), tool: Tool.
    made: dict[str, frozenset[str]] = field(default_factory=dict)
    # What it gives a value to on import: a name of the module, or Class.name.
    given: frozenset[str] = frozenset()


def bits(first: int, last: int) -> int:
    """The lines from ``first`` to ``last``, as a bit set."""
    return ((1 << (last - first + 1)) - 1) << first


def as_bits(lines: Iterable[int]) -> int:
    found = 0
    for line in lines:
        if line >= 0:
            found |= 1 << line
    return found


def summary(tree: ast.Module) -> Summary:
    """The summary of a parsed file."""
    parts = tuple(
        Part(owner, node.name, node.body[0].lineno, node.end_lineno or node.body[0].lineno)
        for node, owner in functions(tree)
    )
    made: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        makers: list[ast.expr] = []
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets, makers = node.targets, [node.value]
            if isinstance(node.targets[0], ast.Tuple):  # a, b = Tool(), Tool()
                targets = node.targets[0].elts
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
            makers = [node.annotation, *([node.value] if node.value else [])]
        elif isinstance(node, ast.NamedExpr):
            targets, makers = [node.target], [node.value]
        elif isinstance(node, ast.withitem) and node.optional_vars is not None:
            targets, makers = [node.optional_vars], [node.context_expr]
        elif isinstance(node, ast.arg) and node.annotation is not None:
            made.setdefault(node.arg, set()).update(_makers(node.annotation))
        for target in targets:
            name = last_name(target) if isinstance(target, ast.Name | ast.Attribute) else ""
            if name:
                for maker in makers:
                    made.setdefault(name, set()).update(_makers(maker))
    for function, owner in functions(tree):
        if owner is None:  # t = build(): what build returns
            values = [function.returns] if function.returns else []
            values += [n.value for n in ast.walk(function) if isinstance(n, ast.Return) and n.value]
            makes = {name for maker in values for name in _makers(maker)}
            made.setdefault(f"{function.name}()", set()).update(makes)
    given = frozenset(name for _, names in _on_import(tree.body) for name in names)
    makes_known = {name: frozenset(kinds) for name, kinds in made.items() if kinds}
    return Summary(parts, class_bases(tree), makes_known, given)


def _makers(node: ast.expr) -> set[str]:
    """What makes an object: ``Tool`` for ``Tool()`` or ``Tool | None``, ``build()`` for a call."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        try:
            node = ast.parse(node.value, mode="eval").body
        except (SyntaxError, ValueError):
            return set()
    found: set[str] = set()
    pending: list[ast.expr] = [node]
    while pending:
        node = pending.pop()
        if isinstance(node, ast.BoolOp):  # given or Tool()
            pending += node.values
        elif isinstance(node, ast.IfExp):
            pending += [node.body, node.orelse]
        elif isinstance(node, ast.BinOp):  # Tool | None
            pending += [node.left, node.right]
        elif isinstance(node, ast.Subscript):  # Optional[Tool]
            pending.append(node.slice)
        elif isinstance(node, ast.Tuple | ast.List):
            pending += node.elts
        elif isinstance(node, ast.Await):
            pending.append(node.value)
        elif name := last_name(node):
            if name.lstrip("_")[:1].isupper():
                found.add(name)
            elif isinstance(node, ast.Call):
                found.add(f"{name}()")
    return found


def functions(tree: ast.Module) -> Iterator[tuple[Function, str | None]]:
    """The functions and methods of a file, with their class; not the ones inside another."""
    pending: list[tuple[ast.stmt, str | None]] = [(node, None) for node in reversed(tree.body)]
    while pending:
        node, owner = pending.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            yield node, owner
            continue
        inside = node.name if isinstance(node, ast.ClassDef) else owner
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.stmt):
                pending.append((child, inside))
            elif isinstance(child, ast.ExceptHandler | ast.match_case):
                pending += [(statement, inside) for statement in child.body]


def class_bases(tree: ast.Module) -> dict[str, tuple[str, ...]]:
    """The classes of a file, each with the last name of its bases and metaclass."""
    found: dict[str, tuple[str, ...]] = {}
    for node in definitions(tree):
        if isinstance(node, ast.ClassDef):
            given = [*node.bases, *(k.value for k in node.keywords if k.arg == "metaclass")]
            names = (name for base in given if (name := last_name(base)))
            found[node.name] = (*found.get(node.name, ()), *names)
    return found


def last_name(node: ast.expr) -> str:
    """The name something goes by: ``cache`` for ``functools.cache``, called or not."""
    while isinstance(node, ast.Call | ast.Subscript):
        node = node.func if isinstance(node, ast.Call) else node.value
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ""


def local_names(function: Function) -> set[str]:
    """The names local to a function: its parameters, and what it gives a value to."""
    bound = {a.arg for a in ast.walk(function.args) if isinstance(a, ast.arg)}
    outside: set[str] = set()
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Store):
                bound.add(node.id)
        elif isinstance(node, ast.Global | ast.Nonlocal):
            outside.update(node.names)
        elif not isinstance(node, _SCOPES):
            pending += ast.iter_child_nodes(node)
    return bound - outside


def uses_of(function: Function) -> Uses:
    """What a function uses: in its body, and in its decorators and defaults on import."""
    found = uses_in(function.body, local_names(function))
    defaults = [*function.args.defaults, *(d for d in function.args.kw_defaults if d is not None)]
    for use in uses_in([_statement(given) for given in (*function.decorator_list, *defaults)]):
        found[use] = 0
    return found


def _statement(expression: ast.expr) -> ast.stmt:
    return ast.copy_location(ast.Expr(expression), expression)


def uses_in(nodes: Iterable[ast.AST], bound: Collection[str] = ()) -> Uses:
    """What some code uses, with the lines where it does; not its own ``bound`` names."""
    found: Uses = {}
    # The lines of a statement are run together; a block runs apart from what leads to it.
    pending = [(node, 0) for node in nodes]
    while pending:
        node, lines = pending.pop()
        if isinstance(node, ast.stmt):
            first = node.lineno
            body = getattr(node, "body", None) or getattr(node, "cases", None)
            if body:
                heads = [n for n in ast.iter_child_nodes(node) if not isinstance(n, ast.stmt)]
                last = max((getattr(n, "end_lineno", None) or first for n in heads), default=first)
                start = getattr(body[0], "lineno", None) or last + 1
                lines = bits(first, max(first, min(last, start - 1)))
            else:
                lines = bits(first, node.end_lineno or first)
        for use in _uses(node, bound):
            found[use] = found.get(use, 0) | lines
        pending += [(child, lines) for child in ast.iter_child_nodes(node)]
    return found


def _uses(node: ast.AST, bound: Collection[str]) -> Iterator[Use]:
    """What a node uses by itself."""
    if isinstance(node, ast.Name):
        if isinstance(node.ctx, ast.Load) and node.id not in bound:
            yield Use(node.id)
    elif isinstance(node, ast.Attribute):
        if isinstance(node.ctx, ast.Load):
            yield _member(node)
    elif isinstance(node, ast.Call):
        match node.args:
            case [whose, ast.Constant(value=str(name)), *_] if last_name(node.func) == "getattr":
                yield _member(ast.Attribute(whose, name))
            case [whose, _, *_] if last_name(node.func) == "getattr":
                yield _member(ast.Attribute(whose, ANY))
        if isinstance(node.func, ast.Name | ast.Attribute):
            yield _member(ast.Attribute(node.func, "__call__"))
    # An operator is a method of its objects, when what they are is known.
    elif isinstance(node, ast.BinOp | ast.AugAssign):
        operator = _OPERATORS[type(node.op)]
        left, right = (
            (node.left, node.right) if isinstance(node, ast.BinOp) else (node.target, node.value)
        )
        yield _member(ast.Attribute(left, f"__{operator}__"))
        yield _member(ast.Attribute(left, f"__i{operator}__"))
        yield _member(ast.Attribute(right, f"__r{operator}__"))
    elif isinstance(node, ast.Subscript):
        yield _member(ast.Attribute(node.value, "__getitem__"))
    elif isinstance(node, ast.withitem):
        yield _member(ast.Attribute(node.context_expr, "__enter__"))
        yield _member(ast.Attribute(node.context_expr, "__aenter__"))
    elif isinstance(node, ast.For | ast.AsyncFor | ast.comprehension):
        yield _member(ast.Attribute(node.iter, "__iter__"))


def _member(node: ast.Attribute) -> Use:
    value: ast.expr = node.value
    if isinstance(value, ast.Name):
        return Use(node.attr, True, value.id, value.id, True)
    if isinstance(value, ast.Call):
        if last_name(value.func) in ("super", "type"):
            return Use(node.attr, True, "self", "self", True)
        return Use(node.attr, True, f"{last_name(value.func)}()")
    holder = value.attr if isinstance(value, ast.Attribute) else ""
    while isinstance(value, ast.Attribute):
        value = value.value
    return Use(node.attr, True, holder, value.id if isinstance(value, ast.Name) else "")


@dataclass(eq=False)
class Source:
    """A file as the map knows it."""

    path: str
    module: str  # its dotted name
    text: str
    summary: Summary
    # What it imports: the name here -> the module it comes from, and its name there
    # ("" when the name here is the module itself).
    imports: Mapping[str, tuple[str, str]]
    stars: Collection[str] = ()  # the modules it takes every name from
    _nodes: dict[int, Function] = field(default_factory=dict, repr=False)
    _uses: dict[int, Uses] = field(default_factory=dict, repr=False)
    _giving: dict[str, list[ast.stmt]] | None = field(default=None, repr=False)
    _loaded: dict[str, Uses] = field(default_factory=dict, repr=False)

    def uses(self, part: Part) -> Uses:
        """What a function of the file uses."""
        found = self._uses.get(part.first)
        if found is None:
            if not self._nodes:
                self._nodes = {f.body[0].lineno: f for f, _ in functions(parse(self.text))}
            found = self._uses[part.first] = uses_of(self._nodes[part.first])
        return found

    def loaded(self, name: str) -> Uses:
        """What the statements giving ``name`` its value on import use.

        ``name`` is one of the module, or ``Class.name``.
        """
        if name not in self.summary.given:
            return {}
        found = self._loaded.get(name)
        if found is None:
            if self._giving is None:
                self._giving = {}
                for node, names in _on_import(parse(self.text).body):
                    for given in names:
                        self._giving.setdefault(given, []).append(node)
            found = self._loaded[name] = dict.fromkeys(uses_in(self._giving.get(name, ())), 0)
        return found


def _on_import(statements: list[ast.stmt], prefix: str = "") -> Iterator[tuple[ast.stmt, set[str]]]:
    """The statements run on import that give names a value, and those names."""
    given = {name for node in statements for name in _assigned(node)}
    for node in statements:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if isinstance(node, ast.ClassDef):
            yield from _on_import(node.body, f"{node.name}.")
            continue
        if isinstance(node, ast.If) and "__name__" in ast.dump(node.test):
            continue  # not run on import
        inside = [s for s in ast.iter_child_nodes(node) if isinstance(s, ast.stmt)]
        if inside:
            yield from _on_import(inside, prefix)
        names = _assigned(node)
        if isinstance(node, ast.Expr):  # TABLE.update(...), register(TABLE, make)
            names |= given & {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
        if names:
            yield node, {prefix + name for name in names}


def _assigned(statement: ast.stmt) -> set[str]:
    """The names a statement gives a value to, or an item of, itself."""
    targets: list[ast.expr] = []
    if isinstance(statement, ast.Assign):
        targets = statement.targets
    elif isinstance(statement, ast.AnnAssign | ast.AugAssign | ast.For):
        targets = [statement.target]
    elif isinstance(statement, ast.With):
        targets = [item.optional_vars for item in statement.items if item.optional_vars]
    names = set()
    for target in targets:
        for single in target.elts if isinstance(target, ast.Tuple | ast.List) else [target]:
            while isinstance(single, ast.Attribute | ast.Subscript | ast.Starred):
                single = single.value
            if isinstance(single, ast.Name):
                names.add(single.id)
    return names


@dataclass(frozen=True)
class Called:
    """A function some code calls."""

    source: Source
    part: Part

    @property
    def path(self) -> str:
        return self.source.path


@dataclass(frozen=True)
class Read:
    """A name some code reads, with what gives it its value on import."""

    source: Source
    name: str
    owner: str | None = None

    @property
    def path(self) -> str:
        return self.source.path


Target = Called | Read


class Project:
    """Finds what a use in one of its files leads to."""

    def __init__(self, sources: Collection[Source]) -> None:
        self._modules = {source.module: source for source in sources}
        self._tops = {part for source in sources for part in source.module.split(".")}
        self._bases: dict[str, set[str]] = {}
        self._below: dict[str, set[str]] = {}
        self._by_name: dict[str, list[Called]] = {}
        self._given: dict[str, list[tuple[str, Source]]] = {}  # by member: its class
        self._made: dict[str, set[str]] = {}
        for source in sources:
            for name, bases in source.summary.bases.items():
                self._bases.setdefault(name, set()).update(bases)
                for base in bases:
                    self._below.setdefault(base, set()).add(name)
            for part in source.summary.parts:
                self._by_name.setdefault(part.name, []).append(Called(source, part))
            for name in source.summary.given:
                owner, _, member = name.rpartition(".")
                if owner:
                    self._given.setdefault(member, []).append((owner, source))
            for name, kinds in source.summary.made.items():
                self._made.setdefault(name, set()).update(kinds)
        self._families: dict[str, frozenset[str]] = {}
        self._known: dict[tuple[Use, str, str | None], tuple[tuple[Target, ...], bool]] = {}

    def has(self, module: str) -> bool:
        """Whether a module is one of the project."""
        return module in self._modules

    def targets(
        self, use: Use, source: Source, owner: str | None
    ) -> tuple[tuple[Target, ...], bool]:
        """What ``use`` leads to, in the code of ``source``, inside class ``owner``.

        And whether that is sure: not when only the name of an object tells its class.
        """
        key = (use, source.path, owner)
        known = self._known.get(key)
        if known is None:
            sure = True
            if use.member:
                found = self._members(use, source, owner)
                if found is None:
                    found, sure = self._guessed(use), False
            else:
                found = self._named(source.module, use.name, set())
            known = self._known[key] = tuple(dict.fromkeys(found)), sure
        return known

    def family(self, name: str) -> frozenset[str]:
        """The classes whose methods an object can have where class ``name`` is expected."""
        known = self._families.get(name)
        if known is None:
            below = _closure({name}, self._below)
            known = self._families[name] = frozenset(_closure(below, self._bases))
        return known

    def makers(self, owner: str) -> list[Called]:
        """The functions run when an object of a class is made."""
        family = self.family(owner)
        return [
            called
            for name in NEW_OBJECT
            for called in self._by_name.get(name, ())
            if called.part.owner in family
        ]

    def _members(self, use: Use, source: Source, owner: str | None) -> list[Target] | None:
        """The members of a class or a module the code names; None when it names neither."""
        if use.direct and use.holder in ("self", "cls") and owner is not None:
            return self._of_classes({owner}, use.name)
        if use.root in source.imports:
            module, original = source.imports[use.root]
            if module.split(".")[0] not in self._tops:
                return []  # of a library
            inside = f"{module}.{original}" if original else module
            if use.direct and inside in self._modules:
                return self._named(inside, use.name, set())
            if use.direct and original in self._bases:
                return self._of_classes({original}, use.name)
        if use.direct and use.holder in source.summary.bases:
            return self._of_classes({use.holder}, use.name)
        return None

    def _guessed(self, use: Use) -> list[Target]:
        """The members an object may have, going by its name or by theirs."""
        # An object: of the classes that anything called so is seen made from.
        kinds = _closure({use.holder, use.holder.removesuffix("()")}, self._made)
        kinds &= self._bases.keys()
        if kinds:
            return self._of_classes(kinds, use.name)
        if use.name in _COMMON or use.name.startswith("__") or use.name == ANY:
            return []
        found = [called for called in self._by_name.get(use.name, ()) if called.part.owner]
        owners = {called.part.owner for called in found if called.part.owner}
        if owners and any(owners <= self.family(name) for name in owners):
            return list(found)
        return []

    def _of_classes(self, names: Iterable[str], member: str) -> list[Target]:
        family = {kind for name in names for kind in self.family(name)}
        if member == ANY:
            return [c for found in self._by_name.values() for c in found if c.part.owner in family]
        found: list[Target] = [
            called for called in self._by_name.get(member, ()) if called.part.owner in family
        ]
        for name, source in self._given.get(member, ()):
            if name in family:
                found.append(Read(source, f"{name}.{member}", name))
        return found

    def _named(self, module: str, name: str, seen: set[tuple[str, str]]) -> list[Target]:
        """What a name of a module stands for, followed through the imports."""
        source = self._modules.get(module)
        if source is None or (module, name) in seen:
            return []
        seen.add((module, name))
        if name == ANY:
            return [Called(source, part) for part in source.summary.parts if part.owner is None]
        found: list[Target] = [
            called
            for called in self._by_name.get(name, ())
            if called.part.owner is None and called.source is source
        ]
        if name in source.summary.bases:
            above = _closure({name}, self._bases)
            for special in (*sorted(NEW_OBJECT), "__call__", "__init_subclass__"):
                made = self._by_name.get(special, ())
                found += [called for called in made if called.part.owner in above]
        if name in source.summary.given:
            found.append(Read(source, name))
        if name in source.imports:
            origin, original = source.imports[name]
            if original:
                found += self._named(origin, original, seen)
        if not found:
            for star in source.stars:
                found += self._named(star, name, seen)
        return found


def _closure(names: Iterable[str], links: Mapping[str, set[str]]) -> set[str]:
    found = set(names)
    pending = list(found)
    while pending:
        for name in links.get(pending.pop(), ()):
            if name not in found:
                found.add(name)
                pending.append(name)
    return found
