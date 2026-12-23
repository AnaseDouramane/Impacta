"""What else changes when a definition comes, goes or is decorated differently.

``@register("pdf")`` puts a function in a table of another module; a new
subclass shows up in ``Base.__subclasses__()``, or in a list its
``__init_subclass__`` or metaclass keeps. No name of the changed module says
so: the tests that count, list or look up what is registered read the table.

This finds those tables, from the decorators and base classes of the changed
definitions: the module-level names and class members that the code behind
them changes. Code of other distributions is not looked into.
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

from impacta.bindings import dotted, modifications, reads
from impacta.imports import ImportStatement, absolute_module

MAX_HOPS = 10
SUBCLASSES = "__subclasses__"
# Methods that run when a class is used as a decorator, or as a metaclass.
_ON_CALL = ("__new__", "__init__", "__call__", "__prepare__", "__set_name__", "register")

_SELF = ("self", "cls", "mcs", "klass")

Function = ast.FunctionDef | ast.AsyncFunctionDef
# local name -> (module, name in it), or (module, None) for a module itself.
ImportTable = dict[str, tuple[str, str | None]]


@dataclass
class Tables:
    """The names per module, and class members, that take note of a definition."""

    names: dict[str, set[str]] = field(default_factory=dict)
    attributes: set[str] = field(default_factory=set)

    def add(self, module: str, name: str) -> None:
        self.names.setdefault(module, set()).add(name)


@dataclass
class _Definition:
    """Where a dotted name leads: a statement at module level of a project module."""

    module: str
    name: str
    node: ast.stmt
    rest: list[str]  # what is read from it: ``route`` of ``app.route``


class Registering:
    """Follows decorators and base classes to what they change, through the project."""

    def __init__(self, modules: Mapping[str, bool], tree_of: Callable[[str], ast.Module | None]):
        self.modules = modules  # every module of the project -> whether it is a package
        self.tree_of = tree_of
        self._imports: dict[int, ImportTable] = {}
        self._found: dict[int, dict[str, ast.stmt]] = {}

    def tables(
        self, module: str, trees: Iterable[ast.Module], decorators: set[str], bases: set[str]
    ) -> Tables:
        """What the ``decorators`` and ``bases`` of definitions of ``module`` change.

        ``trees`` are the module before and after the change: a name is looked
        up in each.
        """
        found = Tables()
        for tree in trees:
            for path in sorted(decorators):
                definition = self._resolve(module, tree, path.split("."))
                if definition is not None:
                    self._decorated(definition, found)
            for path in sorted(bases):
                definition = self._resolve(module, tree, path.split("."))
                if definition is not None:
                    self._subclassed(definition, found, set())
        return found

    def _decorated(self, definition: _Definition, found: Tables) -> None:
        node = definition.node
        if isinstance(node, Function) and not definition.rest:
            self._changed_by(definition.module, node, found, set())
        elif isinstance(node, ast.ClassDef):
            called = definition.rest[:1] or _ON_CALL
            methods = [m for m in node.body if isinstance(m, Function) and m.name in called]
            for method in methods:
                self._changed_by(definition.module, method, found, set())
            if definition.rest and not methods:  # inherited, or made at run time
                found.add(definition.module, definition.name)
        else:
            # An object (app = App()), or something kept on a function (a
            # singledispatch's register): it is what changes.
            found.add(definition.module, definition.name)

    def _subclassed(self, definition: _Definition, found: Tables, seen: set[int]) -> None:
        node = definition.node
        if id(node) in seen:
            return
        seen.add(id(node))
        if not isinstance(node, ast.ClassDef):
            if isinstance(node, ast.Assign | ast.AnnAssign) and not definition.rest:
                found.add(definition.module, definition.name)  # Base = declarative_base()
            return
        found.attributes.add(SUBCLASSES)
        hooks = {"__init_subclass__", *(_ON_CALL[:2] if _is_metaclass(node) else ())}
        for method in node.body:
            if isinstance(method, Function) and method.name in hooks:
                self._changed_by(definition.module, method, found, set())
        tree = self.tree_of(definition.module)
        if tree is None:
            return
        above = [dotted(base) for base in node.bases]
        above += [dotted(k.value) for k in node.keywords if k.arg == "metaclass"]
        for path in above:
            if path:
                base = self._resolve(definition.module, tree, path.split("."))
                if base is not None:
                    self._subclassed(base, found, seen)

    def _changed_by(self, module: str, function: Function, found: Tables, seen: set[int]) -> None:
        """Add what calling ``function`` changes, here or in the functions it calls by name."""
        if id(function) in seen or len(seen) > 100:
            return
        seen.add(id(function))
        tree = self.tree_of(module)
        if tree is None:
            return
        parameters = {a.arg for a in ast.walk(function.args) if isinstance(a, ast.arg)}
        for name, member in modifications(function):
            if name in parameters:
                if member is not None and name in _SELF:
                    found.attributes.add(member)
                continue
            definition = self._resolve(module, tree, [name])
            if definition is None or isinstance(definition.node, Function):
                continue
            if isinstance(definition.node, ast.ClassDef) and member is not None:
                found.attributes.add(member)
            else:
                found.add(definition.module, definition.name)
        for name in reads(function)[0]:
            definition = self._resolve(module, tree, [name])
            if definition is not None and isinstance(definition.node, Function):
                self._changed_by(definition.module, definition.node, found, seen)

    def _resolve(
        self, module: str, tree: ast.Module, parts: list[str], hops: int = 0
    ) -> _Definition | None:
        """The definition ``parts`` lead to from ``module``; None outside the project."""
        if hops > MAX_HOPS:
            return None
        own = self._definitions(tree).get(parts[0])
        if own is not None:
            value = own.value if isinstance(own, ast.Assign | ast.AnnAssign) else None
            if isinstance(value, ast.Name) and value.id != parts[0]:  # register = other
                aliased = self._resolve(module, tree, [value.id, *parts[1:]], hops + 1)
                if aliased is not None:
                    return aliased
            return _Definition(module, parts[0], own, parts[1:])
        table = self._table(module, tree)
        place = table.get(parts[0])
        if place is None:
            for star in (base for key, (base, _) in table.items() if key.startswith("*")):
                other = self.tree_of(star)
                found = self._resolve(star, other, parts, hops + 1) if other is not None else None
                if found is not None:
                    return found
            return None
        base, name = place
        rest = parts[1:] if name is None else [name, *parts[1:]]
        while rest and f"{base}.{rest[0]}" in self.modules:  # import a.b.c; a.b.c.name
            base, rest = f"{base}.{rest[0]}", rest[1:]
        other = self.tree_of(base) if base in self.modules and rest else None
        return self._resolve(base, other, rest, hops + 1) if other is not None else None

    def _definitions(self, tree: ast.Module) -> dict[str, ast.stmt]:
        """What the module itself binds, by name, inside ``if`` and ``try`` too."""
        known = self._found.get(id(tree))
        if known is not None:
            return known
        found: dict[str, ast.stmt] = {}
        pending: list[ast.AST] = [tree]
        while pending:
            for node in ast.iter_child_nodes(pending.pop()):
                if isinstance(node, Function | ast.ClassDef):
                    found[node.name] = node
                elif isinstance(node, ast.Assign):
                    for target in node.targets:
                        for part in ast.walk(target):
                            if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store):
                                found[part.id] = node
                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    found[node.target.id] = node
                elif isinstance(node, ast.If | ast.Try | ast.With | ast.excepthandler):
                    pending.append(node)
        self._found[id(tree)] = found
        return found

    def _table(self, module: str, tree: ast.Module) -> ImportTable:
        known = self._imports.get(id(tree))
        if known is not None:
            return known
        table: ImportTable = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.asname:
                        table[alias.asname] = (alias.name, None)
                    else:
                        top = alias.name.split(".")[0]
                        table[top] = (top, None)
            elif isinstance(node, ast.ImportFrom):
                statement = ImportStatement(module=node.module or "", level=node.level)
                package = self.modules.get(module, False)
                base = absolute_module(statement, module, is_package=package)
                if base is None:
                    continue
                for alias in node.names:
                    if alias.name == "*":
                        table[f"*{base}"] = (base, None)
                    else:
                        table[alias.asname or alias.name] = (base, alias.name)
        self._imports[id(tree)] = table
        return table


def _is_metaclass(node: ast.ClassDef) -> bool:
    """Whether ``node`` looks like a class of classes: it extends ``type``, or an ``...Meta``."""
    names = [dotted(base) or "" for base in node.bases]
    return any(name == "type" or "Meta" in name.split(".")[-1] for name in names)
