import ast

from impacta.calling import (
    Called,
    Part,
    Project,
    Source,
    Summary,
    as_bits,
    bits,
    summary,
    uses_of,
)
from impacta.keeping import CALLS, LACKING, MEMBER, STATE, Keeper, keepers


def _summary(text: str) -> Summary:
    return summary(ast.parse(text))


def _keepers(text: str) -> dict[str, Keeper]:
    return {keeper.name: keeper for keeper in keepers(ast.parse(text))}


def test_line_sets() -> None:
    assert bits(1, 3) == as_bits([1, 2, 3])
    assert as_bits([-1, 4]) == 1 << 4
    assert Part(None, "f", 2, 3).bits == as_bits([2, 3])


def test_summary_names_functions_classes_and_what_makes_objects() -> None:
    found = _summary(
        "class Base: pass\n"
        "class Tool(Base):\n"
        "    def run(self):\n"
        "        self.box = Box()\n"
        "tool = Tool()\n"
        "other: 'Tool | None' = None\n"
        "def build():\n"
        "    return Tool()\n"
    )
    assert [(part.owner, part.name) for part in found.parts] == [("Tool", "run"), (None, "build")]
    assert found.bases["Tool"] == ("Base",)
    assert found.made["tool"] == {"Tool"}
    assert "Tool" in found.made["other"]
    assert found.made["box"] == {"Box"}
    assert found.made["build()"] == {"Tool"}


def _source(module: str, text: str, imports: dict[str, tuple[str, str]] | None = None) -> Source:
    return Source(f"{module.replace('.', '/')}.py", module, text, _summary(text), imports or {})


def _reached(sources: list[Source], start: str) -> set[str]:
    """The functions the function ``start`` of the first file leads to, one step away."""
    project, here = Project(sources), sources[0]
    (part,) = (part for part in here.summary.parts if part.name == start)
    return {
        f"{target.path}:{target.part.owner or ''}.{target.part.name}"
        for use in here.uses(part)
        for target in project.targets(use, here, part.owner)[0]
        if isinstance(target, Called)
    }


def test_calls_are_followed_through_imports_and_objects() -> None:
    tools = _source(
        "p.tools",
        "class Tool:\n    def run(self):\n        return 1\n\n"
        "    def get(self):\n        return 1\n"
        "def one():\n    return 1\n",
    )
    main = _source(
        "p.main",
        "from p.tools import Tool, one as uno\n"
        "tool = Tool()\n"
        "def imported():\n    return uno()\n"
        "def method():\n    return tool.run()\n"
        "def common(box):\n    return box.get('a')\n",
        {"Tool": ("p.tools", "Tool"), "uno": ("p.tools", "one")},
    )
    assert _reached([main, tools], "imported") == {"p/tools.py:.one"}
    assert _reached([main, tools], "method") == {"p/tools.py:Tool.run"}
    # Any dict has a get: an object nothing is known of is not taken for a Tool.
    assert not _reached([main, tools], "common")


def test_a_plain_function_keeps_nothing() -> None:
    assert not _keepers(
        "import re\n"
        "def f(a, b=None):\n"
        "    if b is None:\n"
        "        b = []\n"
        "    b.append(a)\n"
        "    return re.sub('a', 'b', a)\n"
    )


def test_a_method_of_the_base_class_fills_no_global() -> None:
    # cachetools: this is super().setdefault(key, default), written with the name.
    base = "class Cache(dict):\n    pass\n"
    child = "class Timed({}):\n    def setdefault(self, key):\n"
    call = "        return Cache.setdefault(self, key, make())\n"
    assert not _keepers(base + child.format("Cache") + call)
    # An object that puts itself in a table of the module does fill it.
    table = "        return made.setdefault(self, make())\n"
    assert _keepers("made = {}\n" + child.format("dict") + table)["setdefault"].state == {"made"}


def test_cached_functions_and_properties() -> None:
    found = _keepers(
        "import functools\n"
        "@functools.lru_cache(maxsize=None)\n"
        "def f():\n    return 1\n"
        "class C:\n"
        "    @functools.cached_property\n"
        "    def p(self):\n        return 1\n"
    )
    assert (found["f"].kind, found["p"].kind) == (CALLS, MEMBER)
    assert found["p"].owner == "C"


def test_a_value_made_the_first_time() -> None:
    found = _keepers(
        "_made = None\n"
        "def get():\n"
        "    global _made\n"
        "    if _made is None:\n"
        "        _made = build()\n"
        "    return _made\n"
    )
    keeper = found["get"]
    assert (keeper.kind, keeper.state) == (STATE, {"_made"})
    # Run when the value is made, and not when it is kept.
    assert keeper.stores == as_bits([5])


def test_what_a_function_uses() -> None:
    (function,) = ast.parse("def f(x):\n    return helper(x) + tool.box.get(1)\n").body
    assert isinstance(function, ast.FunctionDef)
    used = {(use.name, use.member, use.holder, use.root) for use in uses_of(function)}
    assert ("helper", False, "", "") in used
    assert ("get", True, "box", "tool") in used


def test_values_set_by_name() -> None:
    found = _keepers(
        "class A:\n"
        "    def __post_init__(self):\n"
        "        if self.x is None:\n            object.__setattr__(self, 'x', make())\n\n"
        "    def total(self):\n"
        "        if not hasattr(self, '_total'):\n            setattr(self, '_total', make())\n"
        "        return self._total\n\n"
        "    def __getattr__(self, name):\n"
        "        value = make(name)\n        self.__dict__[name] = value\n"
        "        return value\n\n\n"
        "class B:\n"
        "    def __getattr__(self, name):\n        return getattr(self.inner, name)\n"
    )
    assert {name: keeper.kind for name, keeper in found.items()} == {
        "total": STATE,
        "__getattr__": LACKING,
    }
    assert found["__getattr__"].owner == "A"
