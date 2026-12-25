"""What a change to code that runs at import time can affect, by name.

Code at module level runs once, when the module is imported, outside any test,
so the coverage map cannot tell which tests depend on it. What it does is bind
names: an import binds the imported names, an assignment its targets, a
``def`` or ``class`` statement the function or class. A change there can only
reach a test through code that reads one of those names.

This module finds the names a change rebinds, and the code that reads them.
When a change does something else at import time (calls a function, edits
``__all__``, imports with ``*``), the names are not enough to follow it, and
the caller falls back to the import graph.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable, Collection, Iterable, Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from typing import cast

from impacta.imports import is_type_checking
from impacta.parsing import definitions, parse
from impacta.reaching import runs_anything

# Names whose change affects a module in ways that name lookups do not show.
_OPAQUE_NAMES = {"__getattr__", "__dir__", "__path__", "__builtins__"}
ALL = "__all__"  # resolved by comparing the lists before and after: see exported_names


class Untraceable(Exception):
    """A change at import time that cannot be followed by the names it binds."""


@dataclass
class Bindings:
    """What a change at import time rebinds.

    ``names`` live in the module's namespace and are read as bare names, or as
    attributes of the module; ``attributes`` are class members, read as
    attributes of any object (``self.limit``). Names bound by a changed import
    are kept apart, with where they come from, so that rewriting an import
    without changing what it binds changes nothing.
    """

    names: set[str] = field(default_factory=set)
    attributes: set[str] = field(default_factory=set)
    imports: dict[str, str] = field(default_factory=dict)  # name -> where it is imported from
    # Functions whose decorators or signature changed: their callers run the body.
    headers: list[ast.FunctionDef | ast.AsyncFunctionDef] = field(default_factory=list)
    # Of those, the ones that kept their name and decorators: only what callers
    # pass changed, so they are not rebound (owner class or None, name).
    signatures: dict[tuple[str | None, str], ast.FunctionDef | ast.AsyncFunctionDef] = field(
        default_factory=dict
    )
    # And of these, the ones that do something else for the same call: a default changed.
    defaults: set[tuple[str | None, str]] = field(default_factory=set)
    # What may take note of a definition that changed, came or went, in dotted
    # form: its decorators from elsewhere (``app.route``), and its base classes.
    decorators: set[str] = field(default_factory=set)
    bases: set[str] = field(default_factory=set)
    # Methods, by class and name, that the other side does not have under this name and
    # with these decorators; of a comparison, those that went. And those that came.
    methods: dict[tuple[str, str], ast.FunctionDef | ast.AsyncFunctionDef] = field(
        default_factory=dict
    )
    added: dict[tuple[str, str], ast.FunctionDef | ast.AsyncFunctionDef] = field(
        default_factory=dict
    )
    # Values set in the body of a class, by class and name.
    values: set[tuple[str, str]] = field(default_factory=set)
    # Names imported only under ``if TYPE_CHECKING:``, which no running code can read.
    unrun: set[str] = field(default_factory=set)
    tree: ast.Module | None = None  # the whole file, when it is compared with another

    def rebind(self, owner: str, name: str) -> None:
        """Take a class for another one, for the value of ``name`` in its body."""
        self.names.add(owner)
        self.attributes.add(name)


def changed_bindings(source: str, lines: Iterable[int], other: str | None = None) -> Bindings:
    """Bindings altered by the changed ``lines`` of ``source`` that run at import time.

    Lines inside function bodies are ignored: they do not run at import time.
    With ``other``, the file on the other side of the change, a statement that
    appears unchanged there does not count (a diff marks the lines next to an
    insertion as changed), and imports are compared over the whole file.
    Raises ``Untraceable`` for a change whose effect names cannot describe.
    """
    wanted = set(lines)
    if not wanted and other is None:
        return Bindings()
    try:
        tree = parse(source)
        other_tree = parse(other) if other is not None else None
    except SyntaxError as exc:
        raise Untraceable("the file does not parse") from exc
    functions = {
        node.name: node
        for node in tree.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }
    known = _prints(other_tree.body, owner=None) if other_tree is not None else set()
    scope = _Scope(_module_locals(tree), functions, known, whole_file=other_tree is not None)
    result = Bindings()
    if scope.whole_file:
        # Even with no line changed on this side (lines only added or deleted): the
        # imports are compared with the other side's, which has them all.
        result.tree = tree
        result.imports = _module_imports(tree.body)
        result.unrun = result.imports.keys() - _module_imports(tree.body, run=True).keys()
    if not wanted:
        return result
    _visit_block(tree.body, wanted, result, scope, owner=None)
    if _docstring_lines(tree) & wanted:
        result.names.add("__doc__")
        result.attributes.add("__doc__")
    opaque = (result.names | set(result.imports)) & _OPAQUE_NAMES
    if opaque:
        raise Untraceable(f"changes {sorted(opaque)[0]}")
    return result


def compare(old: Bindings, new: Bindings) -> Bindings:
    """The bindings a change alters, from the file before (``old``) and after (``new``).

    An import counts only for the names it adds, removes or takes from
    somewhere else. Function headers are those of the file before, whose line
    numbers the coverage map knows; so are the methods, those that went.
    """
    imports = {
        name
        for name in old.imports.keys() | new.imports.keys()
        if old.imports.get(name) != new.imports.get(name)
        and not all(name in side.unrun or name not in side.imports for side in (old, new))
    }
    result = Bindings(
        names=old.names | new.names | imports,
        attributes=old.attributes | new.attributes,
        headers=list(old.headers),
        signatures=dict(old.signatures),
        decorators=old.decorators | new.decorators,
        bases=old.bases | new.bases,
        methods=dict(old.methods),
        added=dict(new.methods),
        values=old.values | new.values,
    )
    for owner, name in new.signatures.keys() - old.signatures.keys():
        # A parameter added on a line of its own changes no line of the file before.
        before = _same_function(old.tree, new.signatures[owner, name], owner)
        if before is None:
            _bind(result, {name}, owner)  # its lines are unknown: follow it by name instead
        else:
            result.signatures[(owner, name)] = before
            result.headers.append(before)
    for key, function in new.signatures.items():
        before = result.signatures.get(key)
        if before is not None:
            was, now = _defaults(before), _defaults(function)
            if any(was[name] != now[name] for name in was.keys() & now.keys()):
                result.defaults.add(key)
    return result


def _defaults(function: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, str]:
    """The parameters that have a default value, with that value."""
    args = function.args
    positional = [*args.posonlyargs, *args.args]
    given = [
        *zip(reversed(positional), reversed(args.defaults), strict=False),
        *zip(args.kwonlyargs, args.kw_defaults, strict=True),
    ]
    return {arg.arg: ast.dump(value) for arg, value in given if value is not None}


def _same_function(
    tree: ast.Module | None, function: ast.FunctionDef | ast.AsyncFunctionDef, owner: str | None
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    """The function of another version of the file whose signature alone may differ.

    None when it has no code there, or several functions are like it.
    """
    if tree is None:
        return None
    shape = _shape(function, owner)
    pending: list[tuple[ast.stmt, str | None]] = [(statement, None) for statement in tree.body]
    found = []
    while pending:
        statement, inside = pending.pop()
        if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
            if statement.name == function.name and _shape(statement, inside) == shape:
                found.append(statement)
        elif isinstance(statement, ast.ClassDef):
            pending += [(child, statement.name) for child in statement.body]
        elif isinstance(statement, ast.If | ast.Try | ast.With | ast.For | ast.While):
            pending += [(child, inside) for child in _children(statement)]
    return found[0] if len(found) == 1 and runs_anything(found[0].body) else None


@dataclass
class _Scope:
    locals: set[str]  # names the module binds itself, not by importing them
    functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef]
    known: set[str] = field(default_factory=set)  # statements as they are on the other side
    whole_file: bool = False  # imports are compared over the whole file
    inner: set[str] = field(default_factory=set)  # classes in the body of another


def exported_names(source: str) -> set[str] | None:
    """The strings in a module's ``__all__``, or None if it is not a plain list of strings."""
    try:
        tree = parse(source)
    except SyntaxError:
        return None
    names: set[str] = set()
    for statement in tree.body:
        value: ast.expr | None = None
        if isinstance(statement, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == ALL for t in statement.targets
        ):
            names = set()
            value = statement.value
        elif isinstance(statement, ast.AugAssign | ast.AnnAssign) and _target_names(
            statement.target
        ) == {ALL}:
            value = statement.value
        elif (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Call)
            and isinstance(statement.value.func, ast.Attribute)
            and isinstance(statement.value.func.value, ast.Name)
            and statement.value.func.value.id == ALL
        ):
            call = statement.value
            if call.func.attr == "extend" and len(call.args) == 1:  # type: ignore[attr-defined]
                value = call.args[0]
            elif call.func.attr == "append":  # type: ignore[attr-defined]
                value = ast.List(elts=list(call.args))
            else:
                return None
        elif Matcher(names={ALL}).matches(statement):
            return None
        if value is None:
            continue
        try:
            literal = ast.literal_eval(value)
        except ValueError:
            return None
        items = [literal] if isinstance(literal, str) else literal
        if not isinstance(items, list | tuple) or not all(isinstance(i, str) for i in items):
            return None
        names |= set(items)
    return names


def bound_names(statement: ast.stmt, mutable: Collection[str] = ()) -> set[str]:
    """Names a module-level or class-level statement binds when it runs.

    A method call on one of the module's own objects (``MAPPING.update(...)``,
    with ``MAPPING`` in ``mutable``), or a call handed one, changes that object,
    so it counts as rebinding it. Raises ``Untraceable`` for any other statement that runs for
    its side effects.
    """
    if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
        call = statement.value
        root = _root_name(call.func) if isinstance(call.func, ast.Attribute) else None
        if root is not None and root in mutable:
            return {root}
        # Code from elsewhere handed the module's objects (pm.hook.register_commands(
        # cli=cli)) can change them, and only them: they count as rebound. A function
        # of the module itself can change anything in it, so it is not followed.
        callee = _root_name(call.func)
        handed = (
            set()
            if callee in mutable
            else {
                arg.id
                for arg in (*call.args, *(k.value for k in call.keywords))
                if isinstance(arg, ast.Name) and arg.id in mutable
            }
        )
        if handed:
            return handed
    if isinstance(statement, ast.Import | ast.ImportFrom):
        return set(import_origins(statement))
    if isinstance(statement, ast.Assign | ast.AnnAssign | ast.AugAssign):
        targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
        for target in targets:
            # Setting an attribute or item of something imported (os.environ["X"] = ...)
            # changes state outside the module.
            for part in ast.walk(target):
                if isinstance(part, ast.Attribute | ast.Subscript):
                    root = _root_name(part)
                    if root is not None and root not in mutable:
                        raise Untraceable(f"sets {ast.unparse(target)} at import time")
        return {name for target in targets for name in _target_names(target)}
    if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        return {statement.name}
    type_alias = getattr(ast, "TypeAlias", None)  # Python 3.12+: type X = ...
    if type_alias is not None and isinstance(statement, type_alias):
        return _target_names(statement.name)
    if isinstance(statement, ast.Pass) or _is_docstring(statement):
        return set()
    if isinstance(statement, ast.If | ast.Try | ast.With | ast.For | ast.While):
        names: set[str] = set()
        for child in _children(statement):
            names |= bound_names(child, mutable)
        if isinstance(statement, ast.With):
            for item in statement.items:
                if item.optional_vars is not None:
                    names |= _target_names(item.optional_vars)
        if isinstance(statement, ast.For):
            names |= _target_names(statement.target)
        return names
    raise Untraceable(
        f"a {type(statement).__name__.lower()} statement runs at import time "
        f"(line {statement.lineno})"
    )


def import_origins(statement: ast.Import | ast.ImportFrom) -> dict[str, str]:
    """Names an import binds, with where each comes from."""
    origins = {}
    for alias in statement.names:
        if alias.name == "*":
            raise Untraceable("a star import changed")
        if isinstance(statement, ast.ImportFrom):
            source = f"{'.' * statement.level}{statement.module or ''}:{alias.name}"
            origins[alias.asname or alias.name] = source
        elif alias.asname:
            origins[alias.asname] = alias.name
        else:
            top = alias.name.split(".")[0]
            origins[top] = top
    return origins


@dataclass
class Matcher:
    """What reading a changed binding looks like in one module.

    ``names`` are read as bare names (they are in the module's namespace);
    ``attributes`` as an attribute of anything; ``module_attributes`` as an
    attribute of one of the ``modules`` the module imported (``mod.LIMIT``).
    """

    names: set[str] = field(default_factory=set)
    attributes: set[str] = field(default_factory=set)
    module_attributes: set[str] = field(default_factory=set)
    modules: set[str] = field(default_factory=set)
    # The attributes are only read by name: no ``getattr(x, name)`` can mean one.
    spelled: bool = False

    def __bool__(self) -> bool:
        return bool(self.names or self.attributes or self.module_attributes)

    @property
    def wild(self) -> bool:
        """Whether a read by a name worked out at run time may be one of the attributes."""
        return not self.spelled and bool(self.attributes - _NOT_BY_NAME)

    def matches(self, node: ast.AST) -> bool:
        """Whether ``node`` reads a changed binding."""
        return self.matches_reads(reads(node))

    def matches_reads(self, found: tuple[frozenset[str], dict[str, frozenset[str | None]]]) -> bool:
        """``matches``, given what the node reads (``reads(node)``)."""
        names, attributes = found
        if not self.names.isdisjoint(names) or not self.attributes.isdisjoint(attributes):
            return True
        anything = attributes.get(ANY_ATTRIBUTE)
        if anything is not None and (
            self.wild or (self.module_attributes and not self.modules.isdisjoint(anything))
        ):
            return True
        return any(
            not self.modules.isdisjoint(attributes[attribute])
            for attribute in self.module_attributes & attributes.keys()
        )

    def may_match(self, tree: ast.AST) -> bool:
        """False when nothing in ``tree`` can read a changed binding: no need to look closer."""
        return self.may_match_reads(reads(tree))

    def may_match_reads(
        self, found: tuple[frozenset[str], dict[str, frozenset[str | None]]]
    ) -> bool:
        """``may_match``, given what the tree reads (``reads(tree)``)."""
        names, attributes = found
        if ANY_ATTRIBUTE in attributes and (self.wild or self.module_attributes):
            return True
        return not (
            self.names.isdisjoint(names)
            and self.attributes.isdisjoint(attributes)
            and self.module_attributes.isdisjoint(attributes)
        )


# A read: the line of the statement holding it, then its own first and last line.
_Span = tuple[int, int, int]


@dataclass
class _ReadIndex:
    """Every read in some statements, by what is read: built once, asked per matcher."""

    names: dict[str, list[_Span]] = field(default_factory=dict)
    attributes: dict[str, list[tuple[str | None, _Span]]] = field(default_factory=dict)


_READ_INDEX = "_impacta_read_index"


def read_lines(
    statements: list[ast.stmt], matcher: Matcher, *, owner: ast.AST | None = None
) -> set[int]:
    """Lines where ``statements`` read a changed binding.

    For each read, the line of the statement that holds it and the lines of
    the read itself: a multi-line statement reports at least its first line
    as run, and a read inside a header (an ``if`` test) reports its own. The
    body of a block counts as its own statements. With ``owner`` (the node
    whose body ``statements`` are), the reads are listed once and kept on it.
    """
    index = getattr(owner, _READ_INDEX, None) if owner is not None else None
    if index is None:
        index = _read_index(statements)
        if owner is not None:
            setattr(owner, _READ_INDEX, index)
    lines: set[int] = set()

    def add(span: _Span) -> None:
        statement, start, end = span
        lines.add(statement)
        lines.update(range(start, end + 1))

    for name in matcher.names & index.names.keys():
        for span in index.names[name]:
            add(span)
    for attribute in (matcher.attributes | matcher.module_attributes) & index.attributes.keys():
        anywhere = attribute in matcher.attributes
        for root, span in index.attributes[attribute]:
            if anywhere or root in matcher.modules:
                add(span)
    wild = matcher.wild
    if (wild or matcher.module_attributes) and ANY_ATTRIBUTE in index.attributes:
        for root, span in index.attributes[ANY_ATTRIBUTE]:
            if wild or root in matcher.modules:
                add(span)
    return lines


def _read_index(statements: list[ast.stmt]) -> _ReadIndex:
    index = _ReadIndex()

    def visit(node: ast.AST, statement: ast.stmt) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.stmt):
                visit(child, child)
                continue
            if isinstance(child, ast.Name | ast.Attribute):
                start: int = getattr(child, "lineno", None) or statement.lineno
                end: int = getattr(child, "end_lineno", None) or start
                span = (statement.lineno, start, end)
                if isinstance(child, ast.Name):
                    if not isinstance(child.ctx, ast.Store):
                        index.names.setdefault(child.id, []).append(span)
                elif not _of_text(child):
                    index.attributes.setdefault(child.attr, []).append((_root_name(child), span))
            for dynamic in _dynamic_reads(child):
                start = getattr(child, "lineno", None) or statement.lineno
                end = getattr(child, "end_lineno", None) or start
                index.attributes.setdefault(dynamic[0], []).append(
                    (dynamic[1], (statement.lineno, start, end))
                )
            visit(child, statement)

    for statement in statements:
        visit(statement, statement)
    return index


_READS = "_impacta_reads"


def reads(node: ast.AST) -> tuple[frozenset[str], dict[str, frozenset[str | None]]]:
    """The names ``node`` reads, and its attributes with the name each is read from.

    Worked out once per node and kept on it: the tracer asks again for every
    changed file and every round of following names. Nested statements keep
    theirs as well, so each node is walked once however many enclosing
    statements are asked about (without recursion: an ``elif`` chain nests deep).
    """
    cached = getattr(node, _READS, None)
    if cached is not None:
        return cast(tuple[frozenset[str], dict[str, frozenset[str | None]]], cached)
    # The statements below ``node`` not worked out yet, outermost first.
    order: list[ast.AST] = []
    pending: list[ast.AST] = [node]
    while pending:
        current = pending.pop()
        order.append(current)
        stack = [current]
        while stack:
            for child in ast.iter_child_nodes(stack.pop()):
                if isinstance(child, ast.stmt):
                    if getattr(child, _READS, None) is None:
                        pending.append(child)
                else:
                    stack.append(child)
    for current in reversed(order):  # innermost first: its statements are ready
        names: set[str] = set()
        attributes: dict[str, set[str | None]] = {}
        if isinstance(current, ast.Name):  # asked about a single read itself
            if not isinstance(current.ctx, ast.Store):
                names.add(current.id)
        elif isinstance(current, ast.Attribute) and not _of_text(current):
            attributes.setdefault(current.attr, set()).add(_root_name(current))
        stack = [current]
        while stack:
            for child in ast.iter_child_nodes(stack.pop()):
                if isinstance(child, ast.stmt):
                    inner_names, inner_attributes = getattr(child, _READS)
                    names |= inner_names
                    for attribute, roots in inner_attributes.items():
                        attributes.setdefault(attribute, set()).update(roots)
                    continue
                if isinstance(child, ast.Name):
                    if not isinstance(child.ctx, ast.Store):
                        names.add(child.id)
                elif isinstance(child, ast.Attribute) and not _of_text(child):
                    attributes.setdefault(child.attr, set()).add(_root_name(child))
                for dynamic in _dynamic_reads(child):
                    attributes.setdefault(dynamic[0], set()).add(dynamic[1])
                stack.append(child)
        setattr(
            current, _READS, (frozenset(names), {k: frozenset(v) for k, v in attributes.items()})
        )
    return cast(tuple[frozenset[str], dict[str, frozenset[str | None]]], getattr(node, _READS))


@dataclass
class Reader:
    """A function that reads a changed binding, and the lines of its body.

    ``reads`` are the lines where it does: the statement holding each read.
    A test can only see the changed value through this function if it ran
    one of them.
    """

    name: str
    body: frozenset[int]
    node: ast.FunctionDef | ast.AsyncFunctionDef
    owner: str | None
    reads: frozenset[int] = frozenset()


@dataclass
class ModuleUse:
    """How one module uses changed bindings."""

    readers: list[Reader] = field(default_factory=list)  # functions to find tests for
    names: set[str] = field(default_factory=set)  # names it rebinds from them, at import
    attributes: set[str] = field(default_factory=set)  # class members it rebinds
    at_import: bool = False  # code outside any function reads one
    hinted: bool = False  # one is named in an annotation, and nothing made of it


# Whether something may read the annotations of a function or of a class: given the
# class, and the function in it, if any.
HintsSeen = Callable[[str | None, str | None], bool]


def uses(
    tree: ast.Module,
    matcher: Matcher,
    *,
    strict: bool = True,
    hints_seen: HintsSeen | None = None,
) -> ModuleUse:
    """Functions of ``tree`` that read changed bindings, and what it rebinds from them.

    A function that reads one in its body is a reader. One that reads it in its
    header (a decorator, a default value) is rebound at import time, and so is a
    class whose body reads one. A module-level statement that reads one rebinds
    whatever it binds; one that binds nothing raises ``Untraceable``, unless
    ``strict`` is false: then it only sets ``at_import``. Test files are read that
    way, since whatever they do at import time stays within the file. An annotation
    that names one rebinds nothing when ``hints_seen`` says that nobody reads it.
    """
    use = ModuleUse()
    if matcher:
        seen = hints_seen or (lambda owner, name: True)
        _uses_in_block(tree.body, matcher, use, None, seen, strict, _module_locals(tree))
    return use


def _uses_in_block(
    statements: list[ast.stmt],
    matcher: Matcher,
    use: ModuleUse,
    owner: str | None,
    hints_seen: HintsSeen,
    strict: bool,
    mutable: Collection[str],
) -> None:
    for statement in statements:
        if isinstance(statement, ast.Import | ast.ImportFrom):
            continue  # imports are worked out by the caller
        if isinstance(statement, ast.If) and _only_as_script(statement.test):
            # The body runs only when the module runs as a script, never on
            # import; the condition and an else branch do run.
            if any(matcher.matches(part) for part in _header_nodes(statement)):
                use.at_import = True
                try:
                    _rebind(use, bound_names(statement, mutable), owner)
                except Untraceable:
                    if strict:
                        raise
            _uses_in_block(statement.orelse, matcher, use, owner, hints_seen, strict, mutable)
            continue
        if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
            if any(matcher.matches(part) for part in _header_parts(statement)):
                if any(matcher.matches(part) for part in _run_parts(statement)) or hints_seen(
                    owner, statement.name
                ):
                    use.at_import = True
                    _rebind(use, _function_names(statement, owner), owner)
                else:
                    use.hinted = True
            body = _body_lines(statement)
            if body and any(matcher.matches(child) for child in statement.body):
                reads = frozenset(read_lines(statement.body, matcher, owner=statement))
                use.readers.append(Reader(statement.name, body, statement, owner, reads))
            continue
        if isinstance(statement, ast.ClassDef):
            header = [*statement.decorator_list, *statement.bases, *statement.keywords]
            if any(matcher.matches(part) for part in header):
                use.at_import = True
                _rebind(use, {statement.name}, owner)
            members = len(use.attributes)
            _uses_in_block(
                statement.body, matcher, use, statement.name, hints_seen, strict, mutable
            )
            if len(use.attributes) > members:
                _rebind(use, {statement.name}, owner)
            continue
        if isinstance(statement, ast.If | ast.Try | ast.With | ast.For | ast.While):
            if any(matcher.matches(part) for part in _header_nodes(statement)):
                use.at_import = True
                try:
                    _rebind(use, bound_names(statement, mutable), owner)
                except Untraceable:
                    if strict:
                        raise
            _uses_in_block(
                list(_children(statement)), matcher, use, owner, hints_seen, strict, mutable
            )
            continue
        if not matcher.matches(statement):
            continue
        if (
            isinstance(statement, ast.AnnAssign)
            and (statement.value is None or not matcher.matches(statement.value))
            and not matcher.matches(statement.target)
            and not hints_seen(owner, None)
        ):
            use.hinted = True
            continue
        use.at_import = True
        if not strict:
            with suppress(Untraceable):  # code run for its effect: the caller decides
                _rebind(use, bound_names(statement, mutable), owner)
            continue
        try:
            names = bound_names(statement, mutable)
        except Untraceable as exc:
            raise Untraceable(
                f"a changed name is used by code that runs at import time (line {statement.lineno})"
            ) from exc
        _rebind(use, names, owner)


def _rebind(use: ModuleUse, names: set[str], owner: str | None) -> None:
    if owner is None:
        use.names |= names
    else:
        use.attributes |= names
        use.names.add(owner)


def _visit_block(
    statements: list[ast.stmt],
    wanted: set[int],
    result: Bindings,
    scope: _Scope,
    owner: str | None,
) -> None:
    for statement in statements:
        span = _spans(statement)
        if not span & wanted:
            continue
        unchanged = _print(statement, owner) in scope.known
        if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
            header = set(range(_first_line(statement), _body_start(statement)))
            if header & wanted and not unchanged:
                if _shape(statement, owner) in scope.known:
                    result.signatures[(owner, statement.name)] = statement
                    # A route's parameters are part of what its application knows.
                    result.names |= _registries(statement, scope, strict=False)
                else:
                    if owner is None:
                        result.names.add(statement.name)
                    else:
                        result.methods[(owner, statement.name)] = statement
                    result.names |= _registries(statement, scope)
                result.decorators |= _foreign_decorators(statement, scope)
                result.headers.append(statement)
            elif header & wanted and _was_empty(statement, owner, scope):
                # A call left no trace of it: who calls it can only be found by name.
                result.signatures[(owner, statement.name)] = statement
            if _docstring_lines(statement) & wanted:
                _docstring_changed(result, statement, _function_names(statement, owner), owner)
                if _reads_its_docstring(statement):
                    result.names |= _registries(statement, scope, strict=False)
                    result.decorators |= _foreign_decorators(statement, scope)
            continue  # body lines run when called, not at import
        if isinstance(statement, ast.ClassDef):
            header = set(range(_first_line(statement), statement.body[0].lineno))
            if header & wanted and not unchanged:
                _bind(result, {statement.name}, owner)
                result.names |= _registries(statement, scope)
                result.decorators |= _foreign_decorators(statement, scope)
                result.bases |= {name for base in statement.bases if (name := dotted(base))}
                result.bases |= {
                    name
                    for keyword in statement.keywords
                    if keyword.arg == "metaclass" and (name := dotted(keyword.value))
                }
            elif _docstring_lines(statement) & wanted:
                _docstring_changed(result, statement, {statement.name}, owner)
            if owner is not None:
                scope.inner.add(statement.name)
            _visit_block(statement.body, wanted, result, scope, owner=statement.name)
            continue
        if isinstance(statement, ast.If) and (
            is_type_checking(statement.test) or _only_as_script(statement.test)
        ):
            # Never run by an import; a test that runs the file as a script ran the lines.
            _visit_block(statement.orelse, wanted, result, scope, owner)
            continue
        if isinstance(statement, ast.If | ast.Try | ast.With | ast.For | ast.While):
            inner = [child for child in _children(statement) if _spans(child) & wanted]
            outside = wanted & span - set().union(*(_spans(child) for child in inner))
            if outside - _blank_or_keyword_lines(statement, inner) and not unchanged:
                _bind(result, bound_names(statement, scope.locals), owner)  # its header changed
            _visit_block(inner, wanted, result, scope, owner)
            continue
        if _is_docstring(statement) or unchanged:
            continue
        if isinstance(statement, ast.Import | ast.ImportFrom) and owner is None:
            if not scope.whole_file:
                result.imports.update(import_origins(statement))
            continue
        names = bound_names(statement, scope.locals)
        plain = (
            isinstance(statement, ast.Assign | ast.AnnAssign)
            and owner not in scope.inner
            # What a call makes may take note of the class it is in.
            and not any(isinstance(node, ast.Call) for node in ast.walk(statement))
        )
        if owner is not None and plain:
            result.values |= {(owner, name) for name in names}
        else:
            _bind(result, names, owner)


def _docstring_changed(
    result: Bindings,
    definition: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
    names: set[str],
    owner: str | None,
) -> None:
    """A definition's docstring changed: who can see it?

    Some decorators read it while the module is imported (click and typer
    turn it into a command's help): under one of those the definition counts
    as rebound. Otherwise only code reading ``__doc__`` sees it.
    """
    if _reads_its_docstring(definition):
        _bind(result, names, owner)
    else:
        result.attributes.add("__doc__")


def _reads_its_docstring(
    definition: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
) -> bool:
    return any(_decorator_name(d) in _DOCSTRING_CONSUMERS for d in definition.decorator_list)


# Decorators known to make a docstring behaviour: a command's help (click,
# typer), an endpoint's description in an API schema (FastAPI, Flask), a tool's
# description for a model (MCP), a fixture's help (pytest).
_DOCSTRING_CONSUMERS = frozenset(
    {
        "command",
        "group",
        "callback",
        "route",
        "api_route",
        "websocket",
        "get",
        "post",
        "put",
        "patch",
        "delete",
        "head",
        "options",
        "tool",
        "prompt",
        "resource",
        "fixture",
    }
)


def _decorator_name(decorator: ast.expr) -> str | None:
    if isinstance(decorator, ast.Call):
        decorator = decorator.func
    if isinstance(decorator, ast.Attribute):
        return decorator.attr
    if isinstance(decorator, ast.Name):
        return decorator.id
    return None


def _docstring_lines(node: ast.Module | ast.stmt) -> set[int]:
    """The lines of the docstring of a module, class or function, if it has one."""
    body = getattr(node, "body", None)
    if not body or not _is_docstring(body[0]):
        return set()
    first = body[0]
    return set(range(first.lineno, (first.end_lineno or first.lineno) + 1))


def _print(statement: ast.stmt, owner: str | None) -> str:
    """What a statement does at import time, independent of where it sits in the file.

    For a function or class, its header; for a block, its condition or items;
    for anything else, the whole statement.
    """
    if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
        parts: list[ast.AST] = [*_header_parts(statement), statement.args]
        detail = f"{type(statement).__name__}:{statement.name}"
    elif isinstance(statement, ast.ClassDef):
        parts = [*statement.decorator_list, *statement.bases, *statement.keywords]
        detail = f"class:{statement.name}"
    elif isinstance(statement, ast.If | ast.Try | ast.With | ast.For | ast.While):
        parts = _header_nodes(statement)
        detail = type(statement).__name__
    else:
        parts = [statement]
        detail = "statement"
    dumped = "|".join(ast.dump(part, include_attributes=False) for part in parts)
    return f"{owner}:{detail}:{dumped}"


def _shape(function: ast.FunctionDef | ast.AsyncFunctionDef, owner: str | None) -> str:
    """A function's name, kind and decorators: all of its header but the signature."""
    decorators = "|".join(ast.dump(d, include_attributes=False) for d in function.decorator_list)
    return f"{owner}:shape:{type(function).__name__}:{function.name}:{decorators}"


def _was_empty(
    function: ast.FunctionDef | ast.AsyncFunctionDef, owner: str | None, scope: _Scope
) -> bool:
    """Whether a function held only a docstring, and has code on the other side."""
    if runs_anything(function.body) or _filled(function, owner) not in scope.known:
        return False
    return not any(ast.unparse(d).endswith("overload") for d in function.decorator_list)


def _filled(function: ast.FunctionDef | ast.AsyncFunctionDef, owner: str | None) -> str:
    """Says that a function of this name has code in its body."""
    return f"{owner}:filled:{function.name}"


def _prints(statements: list[ast.stmt], owner: str | None) -> set[str]:
    """Prints of every statement that runs at import time, nested ones included."""
    prints = set()
    for statement in statements:
        prints.add(_print(statement, owner))
        if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
            prints.add(_shape(statement, owner))
            if runs_anything(statement.body):
                prints.add(_filled(statement, owner))
        if isinstance(statement, ast.ClassDef):
            prints |= _prints(statement.body, statement.name)
        elif isinstance(statement, ast.If | ast.Try | ast.With | ast.For | ast.While):
            prints |= _prints(list(_children(statement)), owner)
    return prints


def _module_imports(statements: list[ast.stmt], *, run: bool = False) -> dict[str, str]:
    """Every name a module binds by importing, outside functions and classes.

    With ``run``, without those only a type checker imports.
    """
    origins: dict[str, str] = {}
    for statement in statements:
        if isinstance(statement, ast.Import | ast.ImportFrom):
            with suppress(Untraceable):  # a star import binds names no one can list
                origins.update(import_origins(statement))
        elif run and isinstance(statement, ast.If) and is_type_checking(statement.test):
            origins.update(_module_imports(statement.orelse, run=run))
        elif isinstance(statement, ast.If | ast.Try | ast.With | ast.For | ast.While):
            origins.update(_module_imports(list(_children(statement)), run=run))
    return origins


def _bind(result: Bindings, names: set[str], owner: str | None) -> None:
    """Record names bound in the module (no owner) or in the body of class ``owner``."""
    if owner is None:
        result.names |= names
    else:
        result.attributes |= names
        result.names.add(owner)


def _function_names(
    function: ast.FunctionDef | ast.AsyncFunctionDef, owner: str | None
) -> set[str]:
    # Dunder methods are reached through the class, and their names are everywhere
    # (super().__init__): the class is the precise handle.
    if owner is not None and function.name.startswith("__") and function.name.endswith("__"):
        return set()
    return {function.name}


def dotted(node: ast.expr) -> str | None:
    """``a.b.c`` for a name or a chain of attributes, whatever is called or indexed on the way."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute | ast.Subscript | ast.Call):
        if isinstance(node, ast.Attribute):
            parts.append(node.attr)
        node = node.func if isinstance(node, ast.Call) else node.value
    return ".".join([node.id, *reversed(parts)]) if isinstance(node, ast.Name) else None


def _foreign_decorators(
    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef, scope: _Scope
) -> set[str]:
    """The decorators of ``node`` the module did not define itself, in dotted form."""
    names = {dotted(decorator) for decorator in node.decorator_list}
    return {name for name in names if name and name.split(".")[0] not in scope.locals}


def _registries(
    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
    scope: _Scope,
    *,
    strict: bool = True,
) -> set[str]:
    """Module-level objects a decorator registers ``node`` with (``@cli.command()``).

    A decorator that is a method of a module-level object (``@app.route(...)``)
    changes that object. A decorator function of the module itself is followed
    only when it does nothing to module state: no ``global``, no call on a
    module-level object (``registry.append(func)``).
    """
    roots = set()
    for decorator in node.decorator_list:
        call = decorator.func if isinstance(decorator, ast.Call) else decorator
        root = call
        while isinstance(root, ast.Call | ast.Attribute | ast.Subscript):
            root = root.func if isinstance(root, ast.Call) else root.value
        if not isinstance(root, ast.Name) or root.id not in scope.locals:
            continue
        if not isinstance(call, ast.Name):
            roots.add(root.id)
        elif strict and not _is_pure(scope.functions.get(call.id), scope.locals):
            raise Untraceable(f"the decorator {root.id} may change module state")
    return roots


def _is_pure(
    function: ast.FunctionDef | ast.AsyncFunctionDef | None, module_names: set[str]
) -> bool:
    """Whether a module's own decorator leaves module state alone, as far as code shows."""
    if function is None:
        return False
    for child in ast.walk(function):
        if isinstance(child, ast.Global | ast.Nonlocal):
            return False
        if isinstance(child, ast.Call):
            root = child.func
            while isinstance(root, ast.Attribute | ast.Subscript | ast.Call):
                root = root.func if isinstance(root, ast.Call) else root.value
            if (
                isinstance(root, ast.Name)
                and root.id in module_names
                and root is not child.func  # a method call on it, not calling it
            ):
                return False
    return True


def state_writes(source: str, lines: Iterable[int]) -> set[str]:
    """Module-level names that the functions holding ``lines`` modify in place.

    A function that appends to a module's list, fills its dict or rebinds a
    ``global`` leaves state behind for whatever runs next, other tests
    included: a test that reads the name sees the change even though it never
    calls the function. Its value at import is untouched, so the import-time
    rules do not see it.
    """
    wanted = set(lines)
    if not wanted:
        return set()
    try:
        tree = parse(source)
    except SyntaxError:
        return set()
    module_names = _module_values(tree)
    if not module_names:
        return set()
    written: set[str] = set()
    for node in definitions(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        body = set(range(node.body[0].lineno, (node.end_lineno or node.lineno) + 1))
        if (body - _docstring_lines(node)) & wanted:
            written |= modified_names(node) & module_names
    return written


def modified_names(function: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    """Names from outside ``function`` whose object it changes in place, or rebinds."""
    parameters = {a.arg for a in ast.walk(function.args) if isinstance(a, ast.arg)}
    return {name for name, _ in modifications(function)} - parameters


def modifications(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
) -> set[tuple[str, str | None]]:
    """What ``function`` changes that outlives it: a name, and the member of it, if one.

    The name comes from outside the function, or is one of its parameters
    (``cls.registry[name] = cls`` gives ``("cls", "registry")``).
    """
    declared: set[str] = set()
    local: set[str] = set()
    parameters = {a.arg for a in ast.walk(function.args) if isinstance(a, ast.arg)}
    for child in ast.walk(function):
        if isinstance(child, ast.Global):
            declared.update(child.names)
        elif isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
            local.add(child.id)
    found: set[tuple[str, str | None]] = set()
    for child in ast.walk(function):
        target: ast.expr | None = None
        member: str | None = None
        if (
            isinstance(child, ast.Call)
            and isinstance(child.func, ast.Attribute)
            and child.func.attr in _MUTATORS
        ):
            target = child.func.value  # items.append(...), registry.update(...)
        elif isinstance(child, ast.Subscript | ast.Attribute) and isinstance(
            child.ctx, ast.Store | ast.Del
        ):
            if isinstance(child, ast.Attribute):
                member = child.attr
            target = child.value  # table[key] = ..., settings.debug = ...
        elif isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store | ast.Del):
            if child.id in declared:
                found.add((child.id, None))
            continue
        while isinstance(target, ast.Subscript | ast.Attribute):
            if isinstance(target, ast.Attribute):
                member = target.attr
            target = target.value
        if isinstance(target, ast.Name) and (
            target.id not in local or target.id in declared or target.id in parameters
        ):
            found.add((target.id, member))
    return found


# Methods that change a list, dict, set or deque in place.
_MUTATORS = frozenset(
    {
        "append",
        "extend",
        "insert",
        "add",
        "update",
        "setdefault",
        "pop",
        "popitem",
        "remove",
        "discard",
        "clear",
        "sort",
        "reverse",
        "appendleft",
        "extendleft",
        "rotate",
        "difference_update",
        "intersection_update",
        "symmetric_difference_update",
        "__setitem__",
        "__delitem__",
    }
)


def _module_values(tree: ast.Module) -> set[str]:
    """Names the module binds to values by assignment: not imports, functions or classes."""
    names: set[str] = set()
    for statement in tree.body:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                names |= {n.id for n in ast.walk(target) if isinstance(n, ast.Name)}
        elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
            names.add(statement.target.id)
    return names


def _module_locals(tree: ast.Module) -> set[str]:
    """Names the module binds itself, not by importing them."""
    names = set()
    for statement in tree.body:
        if isinstance(statement, ast.Import | ast.ImportFrom):
            continue
        try:
            names |= bound_names(statement)
        except Untraceable:
            continue
    return names


def _target_names(target: ast.expr) -> set[str]:
    if isinstance(target, ast.Name):
        return {target.id}
    if isinstance(target, ast.Tuple | ast.List):
        return {name for element in target.elts for name in _target_names(element)}
    if isinstance(target, ast.Starred):
        return _target_names(target.value)
    if isinstance(target, ast.Attribute):
        return {target.attr, *_target_names(target.value)}
    if isinstance(target, ast.Subscript):
        return _target_names(target.value)
    return set()


def _header_nodes(statement: ast.stmt) -> list[ast.AST]:
    """The parts of a block statement that are not statements: its condition, items, target."""
    if isinstance(statement, ast.If | ast.While):
        return [statement.test]
    if isinstance(statement, ast.For):
        return [statement.target, statement.iter]
    if isinstance(statement, ast.With):
        return list(statement.items)
    if isinstance(statement, ast.Try):
        return [h.type for h in statement.handlers if h.type is not None]
    return []


def _children(statement: ast.stmt) -> Iterator[ast.stmt]:
    for name in ("body", "orelse", "finalbody"):
        yield from getattr(statement, name, [])
    for handler in getattr(statement, "handlers", []):
        yield from handler.body


def _run_parts(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.AST]:
    """The parts of a function's header whose value it keeps: decorators and defaults."""
    args = function.args
    defaults = [*args.defaults, *(d for d in args.kw_defaults if d is not None)]
    return [*function.decorator_list, *defaults]


def _header_parts(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.AST]:
    args = function.args
    annotations = [
        a.annotation
        for a in (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg)
        if a is not None and a.annotation is not None
    ]
    returns = [function.returns] if function.returns is not None else []
    return [*_run_parts(function), *annotations, *returns]


def _first_line(statement: ast.stmt) -> int:
    decorators: list[ast.expr] = getattr(statement, "decorator_list", [])
    return min([statement.lineno, *(d.lineno for d in decorators)])


def _body_start(function: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    first = function.body[0]
    start = first.lineno
    if start == function.lineno:  # one-liner: the whole function is its header
        return (function.end_lineno or start) + 1
    return start


def _body_lines(function: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[int]:
    start = _body_start(function)
    end = function.end_lineno or start
    return frozenset(range(start, end + 1))


def _spans(statement: ast.stmt) -> set[int]:
    return set(range(_first_line(statement), (statement.end_lineno or statement.lineno) + 1))


def _blank_or_keyword_lines(statement: ast.stmt, inner: list[ast.stmt]) -> set[int]:
    """Lines of a block that hold only ``else:``, ``finally:`` or ``except ...:``.

    An edited ``except`` clause changes which errors are caught, so it is not
    listed here and counts as a change to the block itself.
    """
    lines: set[int] = set()
    for name in ("orelse", "finalbody"):
        block = getattr(statement, name, [])
        if block:
            lines.add(block[0].lineno - 1)
    return lines


def _only_as_script(test: ast.expr) -> bool:
    """Whether a condition holds only when the module runs as a script.

    ``__name__ == "__main__"``, alone or joined to others with ``and``
    (``if sys.platform != "win32" and __name__ == "__main__":``).
    """
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And):
        return any(_only_as_script(value) for value in test.values)
    if not isinstance(test, ast.Compare):
        return False
    sides = [test.left, *test.comparators]
    return (
        len(sides) == 2
        and isinstance(test.ops[0], ast.Eq)
        and any(isinstance(s, ast.Name) and s.id == "__name__" for s in sides)
        and any(isinstance(s, ast.Constant) and s.value == "__main__" for s in sides)
    )


# Stands for every attribute: read by a name worked out at run time.
ANY_ATTRIBUTE = "*"
# Attributes code reads by their own name, not through getattr(obj, name):
# a docstring is read as __doc__ or by inspect.getdoc.
_NOT_BY_NAME = frozenset({"__doc__"})
# Calls that read an attribute named by their second argument.
_GETTERS = {"getattr", "hasattr", "getattr_static"}
# Calls that read one attribute, always the same: inspect.getdoc(obj) reads __doc__.
_FIXED_READERS = {"getdoc": "__doc__"}
# Calls and attributes that read every attribute of their object.
_ALL_READERS = {"vars", "dir", "getmembers", "getmembers_static"}


# Calls that replace something for the length of a test, named by a string:
# patch("shop.api.fetch"), monkeypatch.setattr("shop.api.fetch", fake).
_REPLACERS = {"patch", "setattr", "delattr"}
# The same with the object first: patch.object(api, "fetch"), mocker.spy(api, "fetch").
_MEMBER_REPLACERS = {"object", "setattr", "delattr", "spy"}
_DOTTED_NAME = re.compile(r"[^\W\d]\w*(\.[^\W\d]\w*)+")


def _dynamic_reads(node: ast.AST) -> list[tuple[str, str | None]]:
    """Attributes read other than as ``a.b``: ``getattr(a, "b")``, ``getattr(a, name)``,
    ``vars(a)``, ``a.__dict__``, ``patch("m.b")``. Each is the attribute
    (``ANY_ATTRIBUTE`` when it cannot be known) and the root name it is read
    from: for a name in a string, all of the path before the attribute."""
    if isinstance(node, ast.Attribute) and node.attr == "__dict__":
        return [(ANY_ATTRIBUTE, _root_name(node.value))]
    if not isinstance(node, ast.Call) or not node.args:
        return []
    func = node.func
    called = (
        func.id
        if isinstance(func, ast.Name)
        else func.attr
        if isinstance(func, ast.Attribute)
        else None
    )
    target = node.args[0]
    if called in _GETTERS and len(node.args) >= 2:
        name = node.args[1]
        if isinstance(name, ast.Constant) and isinstance(name.value, str):
            return [(name.value, _root_name(target))]
        return [(ANY_ATTRIBUTE, _root_name(target))]
    if called in _ALL_READERS:
        return [(ANY_ATTRIBUTE, _root_name(target))]
    if called in _FIXED_READERS:
        return [(_FIXED_READERS[called], _root_name(target))]
    if called in _REPLACERS and isinstance(target, ast.Constant) and isinstance(target.value, str):
        if _DOTTED_NAME.fullmatch(target.value) is None:
            return []
        parts = target.value.split(".")
        return [(parts[end], ".".join(parts[:end])) for end in range(1, len(parts))]
    if called in _MEMBER_REPLACERS and len(node.args) >= 2:
        name = node.args[1]
        if isinstance(name, ast.Constant) and isinstance(name.value, str):
            return [(name.value, _root_name(target))]
    return []


def _of_text(node: ast.Attribute) -> bool:
    """``", ".join``: a method of the text itself, never one of the project's."""
    return isinstance(node.value, ast.Constant | ast.JoinedStr)


def _root_name(node: ast.expr) -> str | None:
    while isinstance(node, ast.Attribute | ast.Subscript | ast.Call):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node.id if isinstance(node, ast.Name) else None


def _is_docstring(statement: ast.stmt) -> bool:
    return (
        isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Constant)
        and isinstance(statement.value.value, str)
    )
