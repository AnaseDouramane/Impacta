"""Changes that reach a test through something other than the lines it runs.

Every case is a small package with its tests, and a change that breaks them.
They live in one project, so the map is built once; each change is made,
selected on, and undone.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from helpers import GitRepo, record_map
from impacta.config import load_config
from impacta.engine import select


@dataclass
class Case:
    files: dict[str, str]
    change: dict[str, str]
    tests: tuple[str, ...] = ("test_1", "test_2")
    # What may run beside them: other tests of the same case.
    also: tuple[str, ...] = field(default=())


CASES: dict[str, Case] = {}

TWICE = (
    "from PKG import m\n\n\ndef test_1():\n    assert m.get() == 1\n\n\n"
    "def test_2():\n    assert m.get() == 1\n"
)


def _kept(name: str, getter: str, maker: str, old: str = "return 1", new: str = "return 2") -> None:
    """A value one test makes and another is given: ``maker`` goes into it."""
    assert maker.count(old) == 1
    files = {"PKG/m.py": getter, "PKG/make.py": maker, "test": TWICE}
    CASES[name] = Case(files, {"PKG/make.py": maker.replace(old, new)})


CACHED = (
    "import functools\nfrom PKG import make\n\n\n"
    "@functools.lru_cache(None)\ndef get():\n    return "
)
ONE = "def one():\n    return 1\n"

_kept("cached_function", CACHED + "make.one()\n", ONE)
_kept(
    "cached_through_functions",
    CACHED + "make.first()\n",
    "def first():\n    return second()\n\n\ndef second():\n    def inner():\n"
    "        return 1\n\n    return inner()\n",
)
_kept(
    "cached_constant",
    CACHED + "make.one()\n",
    "V = 1\n\n\ndef one():\n    return V\n",
    "V = 1",
    "V = 2",
)
_kept(
    "cached_method_of_a_subclass",
    CACHED + "make.Real().run()\n",
    "class Base:\n    def run(self):\n        return self.step()\n\n    def step(self):\n"
    "        return 0\n\n\nclass Real(Base):\n    def step(self):\n        return 1\n",
)
_kept(
    "cached_method_of_a_module_object",
    CACHED + "make.tool.box.get('x')\n",
    "class Box:\n    def get(self, key):\n        return 1\n\n\n"
    "class Tool:\n    def __init__(self):\n"
    "        self.box = Box()\n\n\ntool = Tool()\n",
)
_kept(
    "cached_method_of_a_returned_object",
    CACHED + "ask()\n\n\ndef ask():\n    box = make.build()\n    return box.get('x')\n",
    "class Box:\n    def get(self, key):\n        return 1\n\n\ndef build():\n    return Box()\n",
)
_kept(
    "cached_item_of_a_table", CACHED + "make.TABLE['one']()\n", ONE + "\n\nTABLE = {'one': one}\n"
)
_kept("cached_by_a_built_name", CACHED + "getattr(make, 'o' + 'ne')()\n", ONE)
_kept(
    "cached_operator",
    CACHED + "plus(make.P(), make.P())\n\n\ndef plus(x, y):\n    a, b = make.P(), make.P()\n"
    "    return a + b\n",
    "class P:\n    def __add__(self, other):\n        return 1\n",
)
_kept(
    "cached_behind_a_decorator",
    "import functools\nfrom PKG.make import plus\n\n\n@plus\ndef raw():\n    return 1\n\n\n"
    "@functools.lru_cache(None)\ndef get():\n    return raw()\n",
    "def plus(function):\n    def inner():\n        return function() + 0\n\n    return inner\n",
    "+ 0",
    "+ 1",
)
_kept(
    "cached_with_another_cache",
    "import functools\nfrom PKG.make import one\n\n\n@functools.lru_cache(None)\ndef low():\n"
    "    return one()\n\n\n@functools.lru_cache(None)\ndef get():\n    return low()\n",
    ONE,
)
_kept(
    "wrapped_in_a_cache",
    "import functools\nfrom PKG.make import one\n\n\ndef _get():\n    return one()\n\n\n"
    "get = functools.lru_cache(None)(_get)\n",
    ONE,
)
_kept(
    "lazy_global",
    "from PKG.make import Conf\n\n_conf = None\n\n\ndef conf():\n    global _conf\n"
    "    if _conf is None:\n        _conf = Conf()\n    return _conf\n\n\n"
    "def get():\n    return conf().value\n",
    "class Conf:\n    def __init__(self):\n        self.value = self.load()\n\n"
    "    def load(self):\n"
    "        return 1\n",
)
_kept(
    "dict_filled_on_demand",
    "from PKG.make import one\n\n_values = {}\n\n\n"
    "def get():\n    try:\n        return _values['a']\n"
    "    except KeyError:\n        _values['a'] = one()\n        return _values['a']\n",
    ONE,
)
_kept(
    "default_argument_as_a_cache",
    "from PKG.make import one\n\n\ndef get(values={}):\n    if 'a' not in values:\n"
    "        values['a'] = one()\n    return values['a']\n",
    ONE,
)
_kept(
    "value_set_up_once",
    "from PKG.make import one\n\n_value = 0\n_ready = False\n\n\ndef setup():\n"
    "    global _value, _ready\n    if _ready:\n        return\n    _value = one()\n"
    "    _ready = True\n\n\ndef get():\n    setup()\n    return _value\n",
    ONE,
)
_kept(
    "object_with_a_flag",
    "from PKG.make import one\n\n\nclass S:\n    ready = False\n\n    def get(self):\n"
    "        if not self.ready:\n            self.value = one()\n            self.ready = True\n"
    "        return self.value\n\n\ns = S()\n\n\ndef get():\n    return s.get()\n",
    ONE,
)
_kept(
    "singleton_class",
    "from PKG.make import one\n\n\nclass C:\n    _made = None\n\n    def __new__(cls):\n"
    "        if cls._made is None:\n            cls._made = super().__new__(cls)\n"
    "            cls._made.value = one()\n        return cls._made\n\n\n"
    "def get():\n    return C().value\n",
    ONE,
)
_kept(
    "cached_property_of_a_module_object",
    "import functools\nfrom PKG.make import one\n\n\nclass S:\n    @functools.cached_property\n"
    "    def value(self):\n        return one()\n\n\ns = S()\n\n\ndef get():\n    return s.value\n",
    ONE,
)
_kept(
    "cached_coroutine_result",
    "import asyncio\nfrom PKG.make import one\n\n_values = {}\n\n\nasync def ask():\n"
    "    if 'a' not in _values:\n        _values['a'] = await one()\n    return _values['a']\n\n\n"
    "def get():\n    return asyncio.run(ask())\n",
    "async def one():\n    return 1\n",
)
CASES["cached_data_file"] = Case(
    {
        "PKG/m.py": "import functools\nimport pathlib\n\n\n@functools.lru_cache(None)\ndef get():\n"
        "    return int((pathlib.Path(__file__).parent / 'value.txt').read_text())\n",
        "PKG/value.txt": "1",
        "test": TWICE,
    },
    {"PKG/value.txt": "2"},
)

# Registrations: the module that fills a table is not the one read.
REGISTRY = {
    "PKG/table.py": "TABLE = {}\n\n\n"
    "def register(function):\n    TABLE[function.__name__] = function\n"
    "    return function\n",
    "PKG/plugins.py": "from PKG.table import register\n\n\n@register\ndef one():\n    return 1\n",
    "test": "import PKG.plugins\nfrom PKG.table import TABLE\n\n\ndef test_1():\n"
    "    assert sorted(TABLE) == ['one']\n\n\ndef test_2():\n    assert len(TABLE) == 1\n",
}
CASES["registration_added"] = Case(
    REGISTRY,
    {"PKG/plugins.py": REGISTRY["PKG/plugins.py"] + "\n\n@register\ndef two():\n    return 2\n"},
)
CASES["registration_renamed"] = Case(
    REGISTRY,
    {"PKG/plugins.py": REGISTRY["PKG/plugins.py"].replace("def one", "def uno")},
    tests=("test_1",),
    also=("test_2",),
)
CASES["subclass_found_by_its_base"] = Case(
    {
        "PKG/base.py": "class Base:\n    pass\n\n\ndef names():\n"
        "    return sorted(c.__name__ for c in Base.__subclasses__())\n",
        "PKG/kinds.py": "from PKG.base import Base\n\n\nclass One(Base):\n    pass\n",
        "test": "import PKG.kinds\nfrom PKG.base import names\n\n\ndef test_1():\n"
        "    assert names() == ['One']\n",
    },
    {
        "PKG/kinds.py": "from PKG.base import Base\n\n\nclass One(Base):\n    pass\n\n\n"
        "class Two(Base):\n    pass\n"
    },
    tests=("test_1",),
)

# Files used without being opened, or by another process.
CASES["file_that_appears"] = Case(
    {
        "PKG/m.py": "import pathlib\n\n\ndef on():\n"
        "    return (pathlib.Path(__file__).parent / 'flag').exists()\n",
        "test": "from PKG.m import on\n\n\ndef test_1():\n    assert not on()\n",
    },
    {"PKG/flag": ""},
    tests=("test_1",),
)
CASES["file_git_ignores"] = Case(
    {
        "PKG/local.ignored": "1",
        "test": "import pathlib\n\nimport PKG\n\n\ndef test_1():\n"
        "    folder = pathlib.Path(PKG.__file__).parent\n"
        "    assert (folder / 'local.ignored').read_text() == '1'\n",
    },
    {"PKG/local.ignored": "2"},
    tests=("test_1",),
)
CASES["file_read_by_a_child"] = Case(
    {
        "PKG/__main__.py": "import pathlib\n\n"
        "print((pathlib.Path(__file__).parent / 'child.txt').read_text())\n",
        "PKG/child.txt": "1",
        "test": "import subprocess\nimport sys\n\n\ndef test_1():\n"
        "    out = subprocess.check_output([sys.executable, '-m', 'PKG'], text=True)\n"
        "    assert out.strip() == '1'\n",
    },
    {"PKG/child.txt": "2"},
    tests=("test_1",),
)
CASES["source_read_as_text"] = Case(
    {
        "PKG/m.py": "def f():\n    # one\n    return 1\n",
        "test": "import inspect\n\nfrom PKG.m import f\n\n\ndef test_1():\n"
        "    assert 'one' in inspect.getsource(f)\n",
    },
    {"PKG/m.py": "def f():\n    # two\n    return 1\n"},
    tests=("test_1",),
)

# Code run for a test by pytest.
CASES["teardown_of_a_wider_fixture"] = Case(
    {
        "PKG/m.py": "def close():\n    return 1\n",
        "test": "import pytest\n\nfrom PKG.m import close\n\n\n@pytest.fixture(scope='module')\n"
        "def thing():\n    yield 1\n    assert close() == 1\n\n\n"
        "def test_1(thing):\n    assert thing\n",
    },
    {"PKG/m.py": "def close():\n    return 2\n"},
    tests=("test_1",),
)
CASES["fixture_asked_for_by_name"] = Case(
    {
        "PKG/m.py": "def one():\n    return 1\n",
        "test": "import pytest\n\nfrom PKG.m import one\n\n\n@pytest.fixture(scope='module')\n"
        "def value():\n    return one()\n\n\ndef test_1(request):\n"
        "    assert request.getfixturevalue('value') == 1\n\n\ndef test_2(request):\n"
        "    assert request.getfixturevalue('value') == 1\n",
    },
    {"PKG/m.py": "def one():\n    return 2\n"},
)
CASES["hook_of_a_conftest"] = Case(
    {
        "PKG/m.py": "def allowed():\n    return True\n",
        "conftest": "from PKG.m import allowed\n\n\ndef pytest_runtest_setup(item):\n"
        "    assert allowed()\n",
        "test": "def test_1():\n    assert True\n\n\ndef test_2():\n    assert True\n",
    },
    {"PKG/m.py": "def allowed():\n    return False\n"},
)

# Names and signatures.
CASES["signature_a_mock_copies"] = Case(
    {
        "PKG/m.py": "def send(a, b):\n    return a + b\n",
        "test": "from unittest import mock\n\nimport PKG.m\n\n\ndef test_1():\n"
        "    with mock.patch('PKG.m.send', autospec=True) as send:\n        PKG.m.send(1, 2)\n"
        "    assert send.called\n",
    },
    {"PKG/m.py": "def send(a):\n    return a\n"},
    tests=("test_1",),
)
CASES["import_that_fails"] = Case(
    {
        "PKG/m.py": "def f():\n    return 1\n",
        "test": "from PKG.m import f\n\n\ndef test_1():\n    assert f() == 1\n",
    },
    {"PKG/m.py": "import a_module_nobody_has\n\n\ndef f():\n    return 1\n"},
    tests=("test_1",),
)
CASES["module_a_helper_imports"] = Case(
    {
        "PKG/m.py": "def f():\n    return 1\n",
        "helper": "from PKG.m import f\n\n\ndef check():\n    assert f() == 1\n",
        "test": "def test_1():\n    from helper_PKG import check\n\n    check()\n",
    },
    {"PKG/m.py": "def f():\n    return 2\n"},
    tests=("test_1",),
)


def _placed(package: str, files: dict[str, str]) -> Iterator[tuple[str, str]]:
    folder = f"tests/{package}"
    places = {
        "test": f"{folder}/test_{package}.py",
        "conftest": f"{folder}/conftest.py",
        "helper": f"{folder}/helper_{package}.py",
    }
    for path, text in files.items():
        yield places.get(path, path.replace("PKG", package)), text.replace("PKG", package)


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> GitRepo:
    root: Path = tmp_path_factory.mktemp("scenarios")
    repo = GitRepo(root)
    repo.write(".gitignore", ".impacta/\n__pycache__/\n*.ignored\n")
    repo.write(
        "pyproject.toml",
        '[project]\nname = "cases"\nversion = "0"\n'
        '[tool.pytest.ini_options]\npythonpath = ["."]\ntestpaths = ["tests"]\n',
    )
    for name, case in CASES.items():
        repo.write(f"{name}/__init__.py")
        for path, text in _placed(name, case.files):
            repo.write(path, text)
    repo.commit("cases")
    record_map(repo)
    return repo


def test_nothing_is_selected_without_a_change(project: GitRepo) -> None:
    assert not select(load_config(project.root)).nodeids


@pytest.mark.parametrize("name", CASES)
def test_a_change_reaches_its_tests(project: GitRepo, name: str) -> None:
    case = CASES[name]
    before = {path: text for path, text in _placed(name, case.files)}
    changed = dict(_placed(name, case.change))
    try:
        for path, text in changed.items():
            project.write(path, text)
        selected = set(select(load_config(project.root)).nodeids)
    finally:
        for path in changed:
            if path in before:
                project.write(path, before[path])
            else:
                project.remove(path)
    file = f"tests/{name}/test_{name}.py"
    wanted = {f"{file}::{test}" for test in case.tests}
    assert file in selected or wanted <= selected
    # Precise too: no test of another case, nor one that has nothing to do with the change.
    others = {f"{file}::{test}" for test in case.also}
    assert selected <= wanted | others | {file}


def test_a_cached_output_of_a_program_changes_with_the_code_it_runs(tmp_path: Path) -> None:
    repo = GitRepo(tmp_path)
    repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    repo.write("pkg/__init__.py")
    repo.write("pkg/make.py", ONE)
    # Without -S the child would be measured: like this, it may run any code.
    repo.write(
        "pkg/m.py",
        "import functools\nimport subprocess as sp\nimport sys\n\n"
        "PROGRAM = 'import sys; sys.path.insert(0, \".\"); '\n"
        "PROGRAM += 'from pkg.make import one; print(one())'\n"
        "\n\ndef launch():\n"
        "    return sp.run([sys.executable, '-S', '-c', PROGRAM], stdout=sp.PIPE).stdout\n"
        "\n\n@functools.lru_cache(None)\ndef get():\n    return int(launch())\n",
    )
    # Kept as well, but no program goes into it: what it uses is only called like one.
    repo.write(
        "pkg/n.py",
        "import functools\nimport subprocess as sp\n\n\nclass Job:\n"
        "    kind = sp.Popen\n\n    def run(self):\n        return 1\n\n\n"
        "@functools.lru_cache(None)\ndef get():\n"
        "    job = Job()\n    return job.run() if job.kind is sp.Popen else 0\n",
    )
    repo.write(
        "tests/test_m.py",
        "from pkg import m, n\n\n\ndef test_first():\n    assert m.get() == n.get() == 1\n\n\n"
        "def test_given_the_output():\n    assert m.get() == 1\n\n\n"
        "def test_given_the_other():\n    assert n.get() == 1\n",
    )
    repo.commit("project")
    record_map(repo)
    repo.write("pkg/make.py", ONE.replace("return 1", "return 2"))

    assert set(select(load_config(repo.root)).nodeids) == {
        "tests/test_m.py::test_first",
        "tests/test_m.py::test_given_the_output",
    }
