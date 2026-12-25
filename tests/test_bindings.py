import ast

import pytest

from impacta.bindings import (
    Bindings,
    Matcher,
    ModuleUse,
    Untraceable,
    changed_bindings,
    compare,
    exported_names,
    uses,
)

SOURCE = '''\
"""Module docstring."""
import os
from collections import deque as Deque

LIMIT = 10
"""How many items to keep."""

registry = []


def register(func):
    registry.append(func)
    return func


@register
def plain(x=LIMIT):
    return x + 1


class Shape:
    sides = 4
    kind: str = "square"

    def area(self):
        return self.sides * 2

    def __init__(self):
        self.size = LIMIT


if os.name == "nt":
    SEP = "\\\\"
else:
    SEP = "/"

register(Shape)
__all__ = ["plain"]
'''


def lines_of(text: str) -> set[int]:
    return {i for i, line in enumerate(SOURCE.splitlines(), 1) if text in line}


def added(source: str, lines: set[int], other: str | None = None) -> Bindings:
    """What the lines rebind when the change adds them, a member by its class and name."""
    found = compare(Bindings(), changed_bindings(source, lines, other=other))
    for class_name, name in found.added:
        found.names.add(class_name)
        found.attributes |= set() if name.startswith("__") else {name}
    for class_name, name in found.values:
        found.rebind(class_name, name)
    return found


@pytest.mark.parametrize(
    ("marker", "names"),
    [
        ("LIMIT = 10", {"LIMIT"}),
        ("sides = 4", {"Shape"}),
        ('kind: str = "square"', {"Shape"}),
        ("class Shape:", {"Shape"}),
        ('if os.name == "nt":', {"SEP"}),
        ("def area(self):", {"Shape"}),
    ],
)
def test_changed_bindings_name_what_a_statement_binds(marker: str, names: set[str]) -> None:
    assert added(SOURCE, lines_of(marker)).names == names


def test_class_members_are_attributes() -> None:
    value = changed_bindings(SOURCE, lines_of("sides = 4"))
    assert (value.values, value.names, value.attributes) == ({("Shape", "sides")}, set(), set())
    assert added(SOURCE, lines_of("sides = 4")).attributes == {"sides"}
    assert added(SOURCE, lines_of("def area")).attributes == {"area"}
    assert added(SOURCE, lines_of("def __init__")).attributes == set()


def test_an_import_counts_only_for_what_it_binds_differently() -> None:
    old = changed_bindings("from a import x, y\n", {1})
    assert old.imports == {"x": "a:x", "y": "a:y"}
    assert old.names == set()
    new = changed_bindings("from a import x, y, z\nimport os.path\n", {1, 2})
    assert compare(old, new).names == {"z", "os"}
    moved = changed_bindings("from b import x\nfrom a import y\n", {1, 2})
    assert compare(old, moved).names == {"x"}


def test_attribute_docstrings_and_function_bodies_bind_nothing() -> None:
    changed = lines_of('"""How many') | lines_of("return x + 1")
    bindings = changed_bindings(SOURCE, changed)
    assert bindings.names == set()
    assert bindings.headers == []


def test_a_docstring_that_reaches_here_binds_its_owner() -> None:
    # Only docstrings something may read get here (see docstring_lines).
    assert changed_bindings(SOURCE, lines_of('"""Module')).names == {"__doc__"}
    # Undecorated: only code reading __doc__ can see it.
    source = 'def gross():\n    """gross"""\n    return 1\n'
    plain = changed_bindings(source, {2})
    assert (plain.names, plain.attributes) == (set(), {"__doc__"})
    # Decorated: the decorator may read it (a command's help), so gross is rebound.
    source = '@command\ndef gross():\n    """gross"""\n    return 1\n'
    assert changed_bindings(source, {3}).names == {"gross"}


def test_a_changed_header_lists_the_function_for_its_callers() -> None:
    bindings = changed_bindings(SOURCE, lines_of("def area"))
    assert [f.name for f in bindings.headers] == ["area"]
    # A dunder method is reached through its class.
    assert added(SOURCE, lines_of("def __init__")).names == {"Shape"}


def test_decorators_of_a_registry_object_rebind_it() -> None:
    source = (
        "import click\n\n@click.group()\ndef cli():\n    pass\n\n"
        "@cli.command()\n@click.option('--x')\ndef run(x):\n    print(x)\n"
    )
    assert changed_bindings(source, {8}).names == {"run", "cli"}


def test_all_is_left_to_the_caller_and_read_as_a_list() -> None:
    assert changed_bindings(SOURCE, lines_of("__all__ =")).names == {"__all__"}
    assert exported_names(SOURCE) == {"plain"}
    assert exported_names("__all__ = ['a']\n__all__ += ['b']\n__all__.extend(['c'])\n") == {
        "a",
        "b",
        "c",
    }
    assert exported_names("__all__ = names()\n") is None


def test_a_pure_decorator_of_the_module_is_followed() -> None:
    source = (
        "import click\n\n\ndef with_option(fn):\n    return click.option('--x')(fn)\n\n\n"
        "@with_option\ndef run(x):\n    return x\n"
    )
    assert changed_bindings(source, {9}).names == {"run"}


@pytest.mark.parametrize("marker", ["register(Shape)", "@register"])
def test_side_effects_and_module_protocol_are_untraceable(marker: str) -> None:
    with pytest.raises(Untraceable):
        changed_bindings(SOURCE, lines_of(marker))


def test_star_imports_and_broken_files_are_untraceable() -> None:
    with pytest.raises(Untraceable, match="star import"):
        changed_bindings("from os import *\n", {1})
    with pytest.raises(Untraceable, match="parse"):
        changed_bindings("def (:\n", {1})


def test_a_matcher_reads_names_attributes_and_module_attributes() -> None:
    tree = ast.parse("import pkg.mod as m\nx = m.LIMIT + self.size + other.LIMIT\n")
    assert Matcher(names={"x"}).matches(ast.parse("print(x)"))
    assert not Matcher(names={"x"}).matches(tree)  # x is only assigned here
    assert Matcher(attributes={"size"}).matches(tree)
    on_module = Matcher(module_attributes={"LIMIT"}, modules={"m"})
    assert on_module.matches(ast.parse("m.LIMIT"))
    assert not on_module.matches(ast.parse("other.LIMIT"))


def test_uses_finds_readers_and_what_they_rebind() -> None:
    use = uses(ast.parse(SOURCE), Matcher(names={"LIMIT"}))
    # plain reads LIMIT in its default: rebound at import; __init__ reads it in its body.
    assert {r.name for r in use.readers} == {"__init__"}
    assert use.names == {"plain"}


def test_uses_follows_module_level_code() -> None:
    tree = ast.parse("from m import A\nB = A * 2\n\nclass C(B):\n    pass\n")
    assert uses(tree, Matcher(names={"A"})).names == {"B"}
    assert uses(tree, Matcher(names={"B"})).names == {"C"}


def test_uses_refuses_side_effects_on_changed_names() -> None:
    with pytest.raises(Untraceable):
        uses(ast.parse("from m import A\nregister(A)\n"), Matcher(names={"A"}))


def test_a_main_guard_does_not_run_on_import() -> None:
    tree = ast.parse("from m import main\n\nif __name__ == '__main__':\n    main()\n")
    assert uses(tree, Matcher(names={"main"})) == ModuleUse()
    # Joined to another condition with `and`, as rich/ansi.py does.
    joined = (
        "import sys\nfrom m import main\n\nif sys.platform != 'win32' and __name__ == '__main__':\n"
    )
    assert uses(ast.parse(joined + "    main()\n"), Matcher(names={"main"})) == ModuleUse()
    # `or` lets the body run on import.
    either = joined.replace(" and ", " or ") + "    main()\n"
    with pytest.raises(Untraceable):
        uses(ast.parse(either), Matcher(names={"main"}))


def test_a_main_guard_runs_its_condition_and_its_else_branch_on_import() -> None:
    source = (
        "from m import main, FLAG\n\nif __name__ == '__main__':\n    main()\nelse:\n    main()\n"
    )
    with pytest.raises(Untraceable):  # the else branch runs on every import
        uses(ast.parse(source), Matcher(names={"main"}))
    condition = "from m import FLAG\n\nif FLAG and __name__ == '__main__':\n    x = 1\n"
    use = uses(ast.parse(condition), Matcher(names={"FLAG"}))
    assert use.at_import


def test_a_method_call_on_a_module_object_rebinds_it() -> None:
    source = "import pd\nMAPPING = {}\nif pd:\n    MAPPING.update({1: 2})\n"
    assert uses(ast.parse(source), Matcher(names={"pd"})).names == {"MAPPING"}
    with pytest.raises(Untraceable):  # a call on something imported changes it elsewhere
        uses(
            ast.parse("import logging\nfrom m import L\nlogging.basicConfig(L)\n"),
            Matcher(names={"L"}),
        )


def test_a_call_handed_a_module_object_rebinds_it() -> None:
    source = "import pm\nfrom m import X\n\ncli = X()\npm.hook.register(cli=cli)\n"
    assert uses(ast.parse(source), Matcher(names={"X"})).names == {"cli"}
    assert uses(ast.parse(source), Matcher(names={"cli"})).names == {"cli"}


def test_statements_unchanged_on_the_other_side_do_not_count() -> None:
    old = "import yaml\nfrom pydantic import Field\n\nLIMIT = 1\n"
    new = "import yaml\nfrom click import Group\nfrom pydantic import Field\n\nLIMIT = 1\nNEW = 2\n"
    # A diff marks lines next to an insertion as changed: lines 1-2 and 4 here.
    before = changed_bindings(old, {1, 2, 4}, other=new)
    after = changed_bindings(new, {2, 6}, other=old)
    assert compare(before, after).names == {"Group", "NEW"}


def test_a_signature_change_is_for_the_callers_not_a_rebinding() -> None:
    # pytest's xfail gained a parameter in a class whose docstring changed too:
    # the class and the instance built from it are not rebound by that. (A
    # docstring nothing reads never gets here: see docstring_lines.)
    before = (
        "class _XFail:\n    '''Mark a test.'''\n\n"
        "    def __call__(self, reason=''):\n        raise Exception(reason)\n\n\n"
        "xfail = _XFail()\n"
    )
    after = before.replace("reason=''", "reason='', pytrace=True").replace(
        "Mark a test.", "Mark a test.\n\n    pytrace: show a traceback."
    )
    old = compare(
        changed_bindings(before, {4}, other=after),
        changed_bindings(after, {5, 6}, other=before),
    )
    assert old.names == set()
    assert old.attributes == set()
    assert [f.name for f in old.headers] == ["__call__"]
    assert list(old.signatures) == [("_XFail", "__call__")]
    # A new decorator, or a new name, still rebinds it.
    renamed = after.replace("def __call__", "def invoke")
    assert added(renamed, {6}, other=before).attributes == {"invoke"}
    decorated = after.replace("    def __call__", "    @staticmethod\n    def __call__")
    assert added(decorated, {6, 7}, other=before).names == {"_XFail"}


def test_a_parameter_added_on_its_own_line_is_a_signature_change() -> None:
    # sqlite-utils adds "strict=None," to Table.transform(): no line of the file
    # before changed, and the whole class was taken for another one.
    before = "class Table:\n    def transform(\n        self,\n    ):\n        return self\n"
    after = before.replace("self,\n", "self,\n        strict=None,\n")
    old, new = (
        changed_bindings(before, set(), other=after),
        changed_bindings(after, {4}, other=before),
    )
    change = compare(old, new)
    assert (change.names, change.attributes, change.defaults) == (set(), set(), set())
    assert [(f.name, f.lineno) for f in change.headers] == [("transform", 2)]
    assert change.signatures == {("Table", "transform"): change.headers[0]}
    # With two of them, nothing says which one it was.
    two = before + before.replace("class", "if 1:\n  class").replace("\n   ", "\n     ")
    old = changed_bindings(two, set(), other=after)
    assert compare(old, new).names == {"Table"}


def test_a_changed_default_is_told_from_a_new_parameter() -> None:
    before = "def load(path, size=1, *, deep=False):\n    return path\n"
    for after, changed in {
        before.replace("size=1", "size=2"): True,
        before.replace("deep=False", "deep=True"): True,
        before.replace("size=1", "size=1, more=2"): False,
        before.replace("path,", "path: str,"): False,
    }.items():
        change = compare(
            changed_bindings(before, {1}, other=after), changed_bindings(after, {1}, other=before)
        )
        assert bool(change.defaults) is changed, after


def test_reads_match_a_plain_walk() -> None:
    from impacta.bindings import _root_name, reads

    source = "import os\nif a:\n    x = b.c\nelif d:\n    pass\n" + "elif e:\n    f(g.h)\n" * 600
    tree = ast.parse(source)
    for node in ast.walk(tree):  # outer statements first, then everything inside
        names, attributes = set(), {}
        for child in ast.walk(node):
            if isinstance(child, ast.Name) and not isinstance(child.ctx, ast.Store):
                names.add(child.id)
            elif isinstance(child, ast.Attribute):
                attributes.setdefault(child.attr, set()).add(_root_name(child))
        assert reads(node) == (names, {k: frozenset(v) for k, v in attributes.items()})


def test_lines_only_deleted_change_no_import() -> None:
    before = "import os\nimport sys\n\nX = 1\nY = 2\n"
    after = "import os\nimport sys\n\nX = 1\n"
    bindings = compare(
        changed_bindings(before, {5}, other=after), changed_bindings(after, set(), other=before)
    )
    assert bindings.names == {"Y"}
