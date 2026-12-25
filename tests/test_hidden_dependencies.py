"""Tests that depend on a change through something other than the code they run.

Each case is one an outside review found selection missed: a data file reached
by a path built at run time, a folder walked for cases, a renamed file, a name
read through getattr, a docstring a test compares, __all__, module state a
changed function modifies, a renamed module loaded by name.
"""

import shutil
import subprocess
import sys

import pytest

from helpers import GitRepo, build_map
from impacta.config import load_config
from impacta.engine import select


def _project(repo: GitRepo, files: dict[str, str]) -> GitRepo:
    repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    repo.write(
        "pyproject.toml",
        '[project]\nname = "pkg"\nversion = "0"\n'
        '[tool.pytest.ini_options]\npythonpath = ["."]\ntestpaths = ["tests"]\n',
    )
    repo.write("pkg/__init__.py", "")
    repo.write("tests/test_unrelated.py", "def test_unrelated():\n    assert True\n")
    for path, text in files.items():
        repo.write(path, text)
    repo.commit("project")
    build_map(repo)
    return repo


def _selected(repo: GitRepo) -> set[str]:
    return set(select(load_config(repo.root)).nodeids)


def _reached(repo: GitRepo) -> set[str]:
    """The tests selected for what they do, not only to see that a file still loads."""
    tests = select(load_config(repo.root)).tests
    return {t.path for t in tests if any(not reason.startswith("loads ") for reason in t.reasons)}


def test_a_data_file_read_through_a_built_path(git_repo: GitRepo) -> None:
    repo = _project(
        git_repo,
        {
            "pkg/data/values.json": '{"x": 1}\n',
            "pkg/load.py": "import json, pathlib\n"
            "HERE = pathlib.Path(__file__).parent / 'data'\n\n\n"
            "def x(kind):\n    return json.loads((HERE / (kind + '.json')).read_text())['x']\n",
            "tests/test_load.py": "from pkg.load import x\n\n\n"
            "def test_x():\n    assert x('values') == 1\n",
        },
    )
    repo.write("pkg/data/values.json", '{"x": 2}\n')
    assert _selected(repo) == {"tests/test_load.py::test_x"}


def test_a_file_added_to_a_folder_a_test_walks(git_repo: GitRepo) -> None:
    repo = _project(
        git_repo,
        {
            "pkg/cases/one.txt": "1\n",
            "pkg/scan.py": "import pathlib\n\n\ndef total():\n"
            "    folder = pathlib.Path(__file__).parent / 'cases'\n"
            "    return sum(int(p.read_text()) for p in folder.glob('*.txt'))\n",
            "tests/test_scan.py": "from pkg.scan import total\n\n\n"
            "def test_total():\n    assert total() == 1\n",
        },
    )
    repo.write("pkg/cases/two.txt", "2\n")
    assert _selected(repo) == {"tests/test_scan.py::test_total"}


def test_a_renamed_data_file(git_repo: GitRepo) -> None:
    repo = _project(
        git_repo,
        {
            "tests/data/input.csv": "a,b\n",
            "tests/test_csv.py": "import pathlib\n\n\ndef test_csv():\n"
            "    folder = pathlib.Path(__file__).parent / 'data'\n"
            "    assert (folder / 'input.csv').read_text() == 'a,b\\n'\n",
        },
    )
    repo.rename("tests/data/input.csv", "tests/data/in.csv")
    assert _selected(repo) & {"tests/test_csv.py", "tests/test_csv.py::test_csv"}


def test_a_constant_read_through_getattr(git_repo: GitRepo) -> None:
    repo = _project(
        git_repo,
        {
            "pkg/consts.py": "SECRET_NUMBER = 12\nOTHER = 1\n",
            "tests/test_consts.py": "import pkg.consts\n\n\ndef test_secret():\n"
            "    assert getattr(pkg.consts, 'SECRET_' + 'NUMBER') == 12\n",
        },
    )
    repo.write("pkg/consts.py", "SECRET_NUMBER = 14\nOTHER = 1\n")
    assert _selected(repo) == {"tests/test_consts.py::test_secret"}


def test_a_docstring_a_test_compares(git_repo: GitRepo) -> None:
    repo = _project(
        git_repo,
        {
            "pkg/fn.py": 'def gross():\n    """gross"""\n    return 1\n',
            "tests/test_doc.py": "from pkg.fn import gross\n\n\n"
            "def test_doc():\n    assert gross.__doc__ == 'gross'\n",
        },
    )
    repo.write("pkg/fn.py", 'def gross():\n    """net"""\n    return 1\n')
    assert _selected(repo) == {"tests/test_doc.py::test_doc"}


def test_a_docstring_nothing_reads_still_runs_nothing(git_repo: GitRepo) -> None:
    repo = _project(
        git_repo,
        {
            "pkg/fn.py": 'def gross():\n    """gross"""\n    return 1\n',
            "tests/test_fn.py": "from pkg.fn import gross\n\n\n"
            "def test_gross():\n    assert gross() == 1\n",
        },
    )
    repo.write("pkg/fn.py", 'def gross():\n    """net"""\n    return 1\n')
    assert _selected(repo) == set()


def test_all_read_by_a_test(git_repo: GitRepo) -> None:
    repo = _project(
        git_repo,
        {
            "pkg/api.py": "__all__ = ['a', 'b']\n\n\ndef a():\n    return 1\n\n\n"
            "def b():\n    return 2\n",
            "tests/test_api.py": "import pkg.api\n\n\n"
            "def test_public():\n    assert 'b' in pkg.api.__all__\n",
        },
    )
    repo.write(
        "pkg/api.py",
        "__all__ = ['a']\n\n\ndef a():\n    return 1\n\n\ndef b():\n    return 2\n",
    )
    assert _selected(repo) == {"tests/test_api.py::test_public"}


def test_module_state_a_changed_function_modifies(git_repo: GitRepo) -> None:
    repo = _project(
        git_repo,
        {
            "pkg/reg.py": "items = []\n\n\ndef add():\n    items.append(1)\n",
            "tests/test_add.py": "from pkg import reg\n\n\ndef test_add():\n    reg.add()\n",
            "tests/test_seen.py": "from pkg import reg\n\n\n"
            "def test_seen():\n    assert reg.items in ([1], [])\n",
        },
    )
    repo.write("pkg/reg.py", "items = []\n\n\ndef add():\n    items.append(2)\n")
    assert _selected(repo) == {"tests/test_add.py::test_add", "tests/test_seen.py::test_seen"}


def test_a_line_changed_after_its_comment_was(git_repo: GitRepo) -> None:
    code = "def double(n):\n    return n * 2  # twice\n"
    repo = _project(
        git_repo,
        {
            "pkg/double.py": code,
            "tests/test_double.py": "from pkg.double import double\n\n\n"
            "def test_double():\n    assert double(1) == 2\n",
        },
    )
    repo.write("pkg/double.py", code.replace("twice", "two times"))
    assert _selected(repo) == set()
    # No test runs, and the map moves on: it still knows who runs the line.
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--impacta"]
    run = subprocess.run(command, cwd=repo.root, capture_output=True, text=True, check=False)
    assert "2 deselected" in run.stdout, run.stdout + run.stderr
    repo.write("pkg/double.py", code.replace("n * 2  # twice", "n * 3  # two times"))
    assert _selected(repo) == {"tests/test_double.py::test_double"}


def test_the_docstring_of_a_function_that_modifies_module_state(git_repo: GitRepo) -> None:
    reg = 'items = []\n\n\ndef add():\n    """Add one."""\n    items.append(1)\n'
    repo = _project(
        git_repo,
        {
            "pkg/reg.py": reg,
            "tests/test_seen.py": "from pkg import reg\n\n\n"
            "def test_seen():\n    assert reg.items == []\n",
        },
    )
    repo.write("pkg/reg.py", reg.replace("Add one.", "Add one more."))
    assert _selected(repo) == set()


def test_a_renamed_module_loaded_by_name(git_repo: GitRepo) -> None:
    repo = _project(
        git_repo,
        {
            "pkg/plugin_a.py": "def run():\n    return 1\n",
            "tests/test_plugin.py": "import importlib\n\n\ndef test_plugin():\n"
            "    assert importlib.import_module('pkg.' + 'plugin_a').run() == 1\n",
        },
    )
    shutil.move(repo.root / "pkg/plugin_a.py", repo.root / "pkg/plugin_b.py")
    selection = select(load_config(repo.root))
    assert selection.needs_full_suite


@pytest.mark.parametrize("touched", ["tests/test_unrelated.py", "README.md"])
def test_files_nothing_reads_select_nothing_new(git_repo: GitRepo, touched: str) -> None:
    repo = _project(git_repo, {"README.md": "# pkg\n"})
    (repo.root / touched).write_text((repo.root / touched).read_text() + "\n# edited\n")
    assert _selected(repo) <= {"tests/test_unrelated.py::test_unrelated"}


def test_settings_a_root_conftest_reads_while_pytest_starts(git_repo: GitRepo) -> None:
    settings = (
        '[project]\nname = "pkg"\nversion = "0"\n'
        '[tool.pytest.ini_options]\npythonpath = ["."]\ntestpaths = ["tests"]\n'
        "[tool.shop]\nlimit = 3\n"
    )
    repo = _project(
        git_repo,
        {
            "pyproject.toml": settings,
            "conftest.py": "import tomllib\n\n"
            "with open('pyproject.toml', 'rb') as handle:\n"
            "    LIMIT = tomllib.load(handle)['tool']['shop']['limit']\n",
            "tests/test_limit.py": "from conftest import LIMIT\n\n\n"
            "def test_limit():\n    assert LIMIT == 3\n",
        },
    )
    (repo.root / "pyproject.toml").write_text(settings.replace("limit = 3", "limit = 4"))
    assert "tests/test_limit.py::test_limit" in _selected(repo)


SETTINGS = """\
[project]
name = "pkg"
version = "0"
dependencies = []

[tool.pytest.ini_options]
pythonpath = ["."]
testpaths = ["tests"]

[tool.tables]
wide = true
"""


@pytest.mark.parametrize(
    ("old", "new", "seen"),
    [
        ("wide = true", "wide = false", True),
        ("dependencies = []", 'dependencies = ["tables"]', False),
        ('version = "0"', 'version = "1"', False),
    ],
)
def test_an_installed_plugin_reads_only_the_tool_tables(
    git_repo: GitRepo,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    old: str,
    new: str,
    seen: bool,
) -> None:
    site = tmp_path_factory.mktemp("site")
    (site / "tables.py").write_text(
        "from pathlib import Path\n\n\n"
        "def pytest_configure(config):\n    (Path.cwd() / 'pyproject.toml').read_text()\n"
    )
    monkeypatch.setenv("PYTHONPATH", str(site))
    monkeypatch.setenv("PYTEST_PLUGINS", "tables")
    repo = _project(git_repo, {"pyproject.toml": SETTINGS})
    repo.write("pyproject.toml", SETTINGS.replace(old, new))
    assert _selected(repo) == ({"tests/test_unrelated.py::test_unrelated"} if seen else set())


def test_a_test_that_reads_pyproject_sees_every_change(git_repo: GitRepo) -> None:
    test = (
        "import tomllib\n\n\n"
        "def test_version():\n"
        "    with open('pyproject.toml', 'rb') as handle:\n"
        "        assert tomllib.load(handle)['project']['version']\n"
    )
    repo = _project(git_repo, {"pyproject.toml": SETTINGS, "tests/test_version.py": test})
    repo.write("pyproject.toml", SETTINGS.replace('version = "0"', 'version = "1"'))
    assert _selected(repo) == {"tests/test_version.py::test_version"}


def test_a_folder_opened_only_for_the_type_of_the_answer(
    git_repo: GitRepo, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path_factory.mktemp("site")
    (site / "blockbuster").mkdir()
    (site / "blockbuster/__init__.py").write_text("")
    (site / "blockbuster/blockbuster.py").write_text(
        "import os\n\n\n"
        "def _get_os_wrapped_functions():\n"
        "    with os.scandir() as entries:\n        return type(entries)\n"
    )
    monkeypatch.setenv("PYTHONPATH", str(site))
    repo = _project(
        git_repo,
        {
            "tests/test_blocking.py": "import os\n\n"
            "from blockbuster.blockbuster import _get_os_wrapped_functions\n\n\n"
            "def test_type():\n    assert _get_os_wrapped_functions()\n\n\n"
            "def test_folder():\n    assert os.listdir()\n"
        },
    )
    repo.write("notes.txt", "new\n")
    assert _selected(repo) == {"tests/test_blocking.py::test_folder"}


def test_a_change_in_a_main_block_is_seen_by_who_runs_the_script(git_repo: GitRepo) -> None:
    script = (
        "from pkg.table import row\n\n\n"
        "def show():\n    return row(1)\n\n\n"
        "if __name__ == '__main__':\n    print('one')\n    print(show())\n"
    )
    repo = _project(
        git_repo,
        {
            "pkg/table.py": "def row(n):\n    return [n]\n",
            "pkg/script.py": script,
            "tests/test_script.py": "import runpy\n\n"
            "from pkg.script import show\n\n\n"
            "def test_show():\n    assert show() == [1]\n\n\n"
            "def test_run():\n    runpy.run_path('pkg/script.py', run_name='__main__')\n",
        },
    )
    repo.write("pkg/script.py", script.replace("print('one')", "print('two')"))
    assert _selected(repo) == {"tests/test_script.py::test_run"}


def test_a_data_file_is_known_by_who_reads_it(git_repo: GitRepo) -> None:
    repo = _project(
        git_repo,
        {
            "tests/shapes_folder/round.txt": "round\n",
            "tests/shapes_folder/square.txt": "square\n",
            "tests/test_shapes.py": "from pathlib import Path\n\n"
            "SHAPES = Path(__file__).parent / 'shapes_folder'\n\n\n"
            "def read(kind):\n    return (SHAPES / f'{kind}.txt').read_text()\n\n\n"
            "def test_round():\n    assert read('round')\n\n\n"
            "def test_square():\n    assert read('square')\n",
            "tests/test_folder.py": "def test_folder():\n    assert 'shapes_folder'\n",
        },
    )
    repo.write("tests/shapes_folder/round.txt", "very round\n")
    assert _selected(repo) == {"tests/test_shapes.py::test_round"}
    repo.write("tests/shapes_folder/oval.txt", "oval\n")  # no test read it yet
    assert "tests/test_folder.py" in {n.split("::")[0] for n in _selected(repo)}


CASES = """\
from pathlib import Path

import pytest

FOLDER = Path(__file__).parent / "cases"


class Case:
    def __init__(self, path):
        self.name = path.stem
        settings = path.with_suffix(".cfg")
        self.settings = settings.read_text() if settings.exists() else ""


@pytest.mark.parametrize(
    "case", [Case(p) for p in sorted(FOLDER.glob("*.txt"))], ids=lambda case: case.name
)
def test_case(case):
    assert case.settings != "wrong"


def test_every():
    assert FOLDER
"""


def test_the_settings_of_one_case(git_repo: GitRepo) -> None:
    files = {f"tests/cases/{name}.txt": f"{name}\n" for name in ("first", "second", "third")}
    settings = {f"tests/cases/{name}.cfg": "fast\n" for name in ("first", "second")}
    repo = _project(git_repo, {**files, **settings, "tests/test_cases.py": CASES})
    others = {"tests/test_cases.py::test_every"}  # it may use what the file read
    repo.write("tests/cases/first.cfg", "slow\n")
    assert _selected(repo) == others | {"tests/test_cases.py::test_case[first]"}
    repo.write("tests/cases/first.cfg", "fast\n")
    repo.write("tests/cases/third.cfg", "fast\n")
    assert "tests/test_cases.py::test_case[third]" in _selected(repo)
    assert "tests/test_cases.py::test_case[second]" not in _selected(repo)


def test_a_file_named_like_a_case_may_serve_them_all(git_repo: GitRepo) -> None:
    test = (
        "from pathlib import Path\n\nimport pytest\n\n"
        "SETTINGS = Path('tests/config.txt').read_text()\n\n\n"
        "@pytest.mark.parametrize('kind', ['config', 'other'])\n"
        "def test_kind(kind):\n    assert SETTINGS != kind\n"
    )
    repo = _project(git_repo, {"tests/config.txt": "a\n", "tests/test_kinds.py": test})
    repo.write("tests/config.txt", "b\n")
    selected = _selected(repo)
    assert "tests/test_kinds.py::test_kind" in {n.split("[")[0] for n in selected}
    assert selected != {"tests/test_kinds.py::test_kind[config]"}


BOX = """\
import functools

from pkg.make import value


class Box:
    number = 1

    @functools.cached_property
    def content(self):
        return value(self.number)


BOX = Box()


def member(name):
    return getattr(BOX, name)
"""


@pytest.mark.parametrize("said", [False, True])
def test_a_kept_value_read_by_a_name_in_a_string(git_repo: GitRepo, said: bool) -> None:
    name = "content" if said else "number"
    repo = _project(
        git_repo,
        {
            "pkg/make.py": "def value(number):\n    return number\n",
            "pkg/box.py": BOX,
            "tests/test_a.py": "from pkg.box import BOX\n\n\n"
            "def test_first():\n    assert BOX.content == 1\n",
            "tests/test_b.py": "from pkg.box import member\n\n\n"
            f"def test_member():\n    assert member('{name}') == 1\n",
        },
    )
    repo.write("pkg/make.py", "def value(number):\n    return number * 2\n")
    expected = {"tests/test_a.py::test_first"}
    assert _selected(repo) == expected | ({"tests/test_b.py::test_member"} if said else set())


def test_a_kept_answer_on_which_files_there_are(git_repo: GitRepo) -> None:
    # Sphinx keeps modules it found with is_file(): new content changes no such answer.
    repo = _project(
        git_repo,
        {
            "pkg/find.py": "import functools\nfrom pathlib import Path\n\n\n"
            "def path(kind):\n    return Path(f'tests/{kind}.txt')\n\n\n"
            "@functools.cache\ndef has(kind):\n    return path(kind).is_file()\n",
            "tests/data.txt": "one\n",
            "tests/test_a.py": "from pkg.find import has, path\n\n\n"
            "def test_first():\n    assert has('data')\n    assert path('data').read_text()\n",
            "tests/test_b.py": "from pkg.find import has\n\n\n"
            "def test_second():\n    assert has('data')\n",
        },
    )
    repo.write("tests/data.txt", "two\n")
    assert _selected(repo) == {"tests/test_a.py::test_first"}
    (repo.root / "tests/data.txt").unlink()
    assert {"tests/test_a.py::test_first", "tests/test_b.py::test_second"} <= _selected(repo)


VIEWS = """\
import functools
from pathlib import Path

HERE = Path(__file__).parent


@functools.cache
def load(name):
    return (HERE / name).read_text()


class Page:
    template = "page.html"

    def render(self):
        return load(self.template)

    def title(self):
        return "a page"


class Letter(Page):
    template = "letter.html"
"""


def test_a_file_named_in_a_class_goes_to_who_reads_the_name(git_repo: GitRepo) -> None:
    # Django REST framework's renderers name their templates, and Django keeps them:
    # the second test to render one opens no file.
    repo = _project(
        git_repo,
        {
            "pkg/views.py": VIEWS,
            "pkg/page.html": "page\n",
            "pkg/letter.html": "letter\n",
            "tests/test_views.py": "from pkg.views import Letter, Page\n\n\n"
            "def test_page():\n    assert Page().render()\n\n\n"
            "def test_page_again():\n    assert Page().render() != ''\n\n\n"
            "def test_title():\n    assert Page().title() == 'a page'\n\n\n"
            "def test_letter_title():\n    assert Letter().title() == 'a page'\n",
        },
    )
    repo.write("pkg/page.html", "another page\n")
    file = "tests/test_views.py"
    assert _selected(repo) == {f"{file}::test_page", f"{file}::test_page_again"}


def _class_value_change(git_repo: GitRepo, before: str, after: str, using: str) -> set[str]:
    """The tests selected when ``before`` becomes ``after`` in a class that three tests use."""
    repo = _project(
        git_repo,
        {
            "pkg/shapes.py": before,
            "tests/test_shapes.py": "from pkg import shapes\n\n\n"
            f"def test_reads():\n    assert {using}\n\n\n"
            "def test_other():\n    assert shapes.Shape().name() == 'shape'\n",
        },
    )
    repo.write("pkg/shapes.py", after)
    return {test.rpartition("::")[2] for test in _selected(repo)}


SHAPE = """\
import enum
from dataclasses import dataclass
from html.parser import HTMLParser


class Shape:
    sides = 4

    def name(self):
        return "shape"

    def area(self):
        return self.sides
"""


@pytest.mark.parametrize(
    ("line", "using"),
    [
        ("sides = 5", "shapes.Shape().area()"),
        ("sides = 5", "shapes.Shape.sides"),
        ("sides = 5", "getattr(shapes.Shape, 'sides')"),
        ("sides = 5", "getattr(shapes.Shape, 'si' + 'des', 1) or 'sides'"),
    ],
)
def test_a_class_value_goes_to_who_reads_it(git_repo: GitRepo, line: str, using: str) -> None:
    after = SHAPE.replace("sides = 4", line)
    assert _class_value_change(git_repo, SHAPE, after, using) == {"test_reads"}


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("shapes.Shape().area()", "vars(shapes.Shape)"),  # given to what may read it all
        ("class Shape:", "@dataclass\nclass Shape:"),  # its fields
        ("class Shape:", "class Shape(HTMLParser):"),  # a library may read it
        ("    def name", "    twice = sides * 2\n\n    def name"),  # read while made
        ("sides = 4", "sides = int(4)"),  # what a call makes may know its class
    ],
)
def test_a_class_value_others_may_read_goes_to_who_uses_the_class(
    git_repo: GitRepo, old: str, new: str
) -> None:
    before = SHAPE.replace(old, new)
    after = before.replace("sides = 4", "sides = 5").replace("int(4)", "int(5)")
    using = "shapes.Shape().area()".replace(old, new)
    chosen = _class_value_change(git_repo, before, after, using)
    assert chosen >= {"test_reads", "test_other"} or chosen == {"test_shapes.py"}


def test_a_class_value_of_a_test_helper_goes_to_the_tests_using_it(git_repo: GitRepo) -> None:
    helper = "class Helper:\n    size = 1\n\n\n"
    tests = "def test_reads():\n    assert Helper.size\n\n\ndef test_other():\n    assert True\n"
    repo = _project(git_repo, {"tests/test_helper.py": helper + tests})
    repo.write("tests/test_helper.py", helper.replace("1", "2") + tests)
    assert _selected(repo) == {"tests/test_helper.py::test_reads"}


# What Hypothesis's plugin does once the tests are collected: it reads every
# module the tests imported, looking for constants to try.
READS_EVERY_MODULE = """\
import sys
from pathlib import Path


def pytest_collection_modifyitems():
    for module in list(sys.modules.values()):
        file = getattr(module, "__file__", None)
        if file and file.startswith(str(Path.cwd())):
            Path(file).read_bytes()
"""


@pytest.mark.parametrize(
    ("plugin", "reader"), [("_hypothesis_pytestplugin", False), ("tables", True)]
)
def test_a_plugin_that_reads_the_code_of_every_module(
    git_repo: GitRepo,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    plugin: str,
    reader: bool,
) -> None:
    site = tmp_path_factory.mktemp("site")
    (site / f"{plugin}.py").write_text(READS_EVERY_MODULE)
    monkeypatch.setenv("PYTHONPATH", str(site))
    monkeypatch.setenv("PYTEST_PLUGINS", plugin)
    repo = _project(
        git_repo,
        {
            "pkg/one.py": "def one():\n    return 1\n",
            "tests/test_one.py": "from pkg.one import one\n\n\n"
            "def test_one():\n    assert one() == 1\n",
        },
    )
    repo.write("pkg/one.py", "def one():\n    return 2\n")
    unrelated = {"tests/test_unrelated.py::test_unrelated"} if reader else set()
    assert _selected(repo) == {"tests/test_one.py::test_one"} | unrelated


# A cache and a cached property that many tests go through, each with a value of its own.
MANY = """\
import functools

from pkg.make import Options, common, value


class Box:
    def __init__(self, number):
        self.number = number

    @functools.cached_property
    def content(self):
        return value(self.number)


@functools.lru_cache(None)
def shared(number):
    return common(number)


@functools.lru_cache(None)
def asked(number):
    options = {"number": number}
    return options.get("number")


def limit():
    options = Options()
    return options.get("limit")
"""
MADE = """\
def value(number):
    if number == 3:
        return rare(number)
    return number


def rare(number):
    return number


def common(number):
    if number == 5:
        return seldom(number)
    return number


def seldom(number):
    return number


class Options:
    def get(self, name):
        return name
"""


@pytest.mark.parametrize(
    ("changed", "expected"),
    [
        # Each test fills a box of its own: only the one that got there.
        ("def rare(number):\n", {"test_content[3]"}),
        # The first test to ask for a number leaves it to the others.
        ("def common(number):\n", {"test_shared", "test_given"}),
        ("def seldom(number):\n", {"test_shared", "test_given"}),
        # "options" is a dictionary there, whatever has that name elsewhere.
        ("    def get(self, name):\n", {"test_asked[0]"}),
    ],
)
def test_values_that_many_tests_make(git_repo: GitRepo, changed: str, expected: set[str]) -> None:
    many = "@pytest.mark.parametrize('n', range(12))\n"
    repo = _project(
        git_repo,
        {
            "pkg/make.py": MADE,
            "pkg/keep.py": MANY,
            "tests/test_keep.py": "import pytest\n\n"
            "from pkg.keep import Box, asked, limit, shared\n"
            f"\n\n{many}def test_content(n):\n    assert Box(n).content == n\n"
            f"\n\n{many}def test_shared(n):\n    assert shared(n) == n\n"
            "\n\ndef test_given():\n    assert shared(0) == 0\n"
            f"\n\n{many}def test_asked(n):\n    assert asked(n) == n\n"
            "    assert n or limit() == 'limit'\n"
            "\n\ndef test_asked_again():\n    assert asked(0) == 0\n",
        },
    )
    indent = " " * (len(changed) - len(changed.lstrip()) + 4)
    repo.write("pkg/make.py", MADE.replace(changed, f"{changed}{indent}assert True\n"))
    assert _selected(repo) == {f"tests/test_keep.py::{name}" for name in expected}


def test_an_object_shared_by_many_tests(git_repo: GitRepo) -> None:
    repo = _project(
        git_repo,
        {
            "pkg/make.py": "def value():\n    return 1\n",
            "pkg/keep.py": "import functools\n\nfrom pkg.make import value\n\n\n"
            "class Box:\n    def __init__(self):\n        self.name = 'box'\n\n"
            "    @functools.cached_property\n    def content(self):\n        return value()\n\n\n"
            "BOX = Box()\n",
            # Each of the twelve makes the value again, as the first test of a run does.
            "tests/test_box.py": "import pytest\n\nfrom pkg.keep import BOX\n\n\n"
            "@pytest.mark.parametrize('n', range(12))\ndef test_box(n):\n"
            "    vars(BOX).pop('content', None)\n    assert BOX.content == 1\n\n\n"
            "def test_given():\n    assert BOX.content == 1\n",
        },
    )
    repo.write("pkg/make.py", "def value():\n    return 2\n")
    assert "tests/test_box.py::test_given" in _selected(repo)


def test_an_object_shared_by_tests_that_make_their_own(git_repo: GitRepo) -> None:
    repo = _project(
        git_repo,
        {
            "pkg/make.py": "def value():\n    return 1\n",
            "pkg/keep.py": "from pkg.make import value\n\n\n"
            "class Box:\n    def __init__(self):\n        self._content = None\n\n"
            "    def content(self):\n        if self._content is None:\n"
            "            self._content = value()\n        return self._content\n\n\n"
            "BOX = Box()\n",
            "tests/test_box.py": "from pkg.keep import BOX, Box\n\n\n"
            "def test_first():\n    assert BOX.content() == 1\n\n\n"
            # It has a box of its own, and is given what test_first put in the other.
            "def test_second():\n    assert Box() is not BOX\n    assert BOX.content() == 1\n",
        },
    )
    repo.write("pkg/make.py", "def value():\n    return 2\n")
    assert _selected(repo) == {"tests/test_box.py::test_first", "tests/test_box.py::test_second"}


@pytest.mark.parametrize(
    "keep",
    [
        "setattr(self, name, found)",
        "self.__dict__[name] = found",
        "object.__setattr__(self, name, found)",
        "super().__setattr__(name, found)",
    ],
)
def test_an_attribute_made_when_it_is_asked_for(git_repo: GitRepo, keep: str) -> None:
    repo = _project(
        git_repo,
        {
            "pkg/make.py": "def value(name):\n    return name\n",
            "pkg/settings.py": "from pkg.make import value\n\n\n"
            "class Settings:\n    def __getattr__(self, name):\n"
            "        if name.startswith('_'):\n            raise AttributeError(name)\n"
            f"        found = value(name)\n        {keep}\n        return found\n\n\n"
            "settings = Settings()\n",
            "pkg/use.py": "from pkg.settings import settings\n\n\n"
            "def color():\n    return settings.color\n\n\ndef other():\n    return 1\n",
            "tests/test_use.py": "from pkg.settings import Settings\n"
            "from pkg.use import color, other\n\n\n"
            "def test_first():\n    assert color() == 'color'\n\n\n"
            # Python finds the attribute there: no code of the class runs.
            "def test_second():\n    assert color() == 'color'\n\n\n"
            "def test_own():\n    assert Settings().size == 'size'\n\n\n"
            "def test_other():\n    assert other() == 1\n",
        },
    )
    repo.write("pkg/make.py", "def value(name):\n    return name.upper()\n")
    tests = {f"tests/test_use.py::test_{name}" for name in ("first", "second", "own")}
    assert _selected(repo) == tests


def test_what_python_says_about_the_code_is_not_printed(
    git_repo: GitRepo, recwarn: pytest.WarningsRecorder
) -> None:
    repo = _project(
        git_repo,
        {
            "pkg/text.py": "def digits():\n    return '\\d'\n",
            "tests/test_text.py": "from pkg.text import digits\n\n\n"
            "def test_digits():\n    assert len(digits()) == 2\n",
        },
    )
    repo.write("pkg/text.py", "def digits():\n    return '\\d+'\n")
    recwarn.clear()
    assert _selected(repo) == {"tests/test_text.py::test_digits"}
    assert not recwarn.list


# A class whose instance the whole module reads, one that has to have its method,
# and one with a method no test runs.
MARKS = """\
from __future__ import annotations

import abc
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable


class Mark:
    def copy(self):
        return self

    def __copy__(self):
        return self


class Task(abc.ABC):
    @abc.abstractmethod
    def run(self):
        ...


class Print(Task):
    def run(self):
        return 1


class Idle:
    def rest(self):
        return 2


NONE = Mark()


def pick(value=NONE):
    return "none" if value is NONE else value


class Maker:
    def make(self, how: Callable):
        return how()


def call(how: Callable):
    return how()
"""


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        # Only the tests that ran the method: the others never saw it.
        ("    def __copy__(self):\n        return self\n", "", {"test_copy"}),
        ("    def copy(self):\n        return self\n\n", "", {"test_copy"}),
        # Nothing makes the object without the method.
        ("    def run(self):\n        return 1\n", "    pass\n", {"test_run", "test_made"}),
        # No test ran it: whoever names the class may still ask for it.
        ("    def rest(self):\n        return 2\n", "    pass\n", {"test_idle"}),
        # An import for the type checker, that no running code read.
        ("Callable", "Iterable", {"test_call"}),
    ],
)
def test_a_method_or_a_type_that_goes(
    git_repo: GitRepo, before: str, after: str, expected: set[str]
) -> None:
    repo = _project(
        git_repo,
        {
            "pkg/marks.py": MARKS,
            "tests/test_marks.py": "import copy\n\n"
            "from pkg.marks import NONE, Idle, Maker, Print, call, pick\n\n\n"
            "def test_copy():\n    assert copy.copy(NONE).copy() is NONE\n\n\n"
            "def test_pick():\n    assert pick() == 'none'\n\n\n"
            "def test_run():\n    assert Print().run() == 1\n\n\n"
            "def test_made():\n    assert Print() is not None\n\n\n"
            "def test_idle():\n    assert hasattr(Idle, 'rest')\n\n\n"
            "def test_maker():\n    assert Maker()\n\n\n"
            "def test_call():\n    assert call(lambda: 3) == 3\n",
        },
    )
    repo.write("pkg/marks.py", MARKS.replace(before, after))
    assert _reached(repo) == {f"tests/test_marks.py::{name}" for name in expected}


SHAPES = """\
import json

import attr


class Shape:
    def area(self):
        return 1


class Square(Shape):
    pass


class Encoder(json.JSONEncoder):
    pass


class Visitor:
    def visit(self, kind):
        return getattr(self, "visit_" + kind, self.other)()

    def other(self):
        return "other"


@attr.s
class Point:
    x = attr.ib(default=0)


class Listed(type):
    def __init__(cls, name, bases, given):
        super().__init__(name, bases, given)
        cls.known = [key for key in given if not key.startswith("_")]


class Form(metaclass=Listed):
    def fields(self):
        return self.known


def register(cls):
    REGISTERED.extend(key for key in dir(cls) if not key.startswith("_"))
    return cls


REGISTERED = []


@register
class Command:
    def names(self):
        return REGISTERED


class Record:
    def __init__(self):
        self.__dict__.update({"kind": 1})

    def public(self):
        return [key for key in dir(self) if not key.startswith("_")]

    def held(self):
        return list(self.__dict__), type(self).__dict__["kind_of"]

    kind_of = "record"


def described(shape):
    return shape.area()


def flat(shape):
    return isinstance(shape, Shape)
"""


ZOOM = "    def zoom(self):\n        return 0\n\n"


@pytest.mark.parametrize(
    ("after", "added", "expected"),
    [
        # Nothing asks for it yet, but for a method that lists what an object has.
        ("class Square(Shape):\n", ZOOM, {"test_public"}),
        ('    kind_of = "record"\n', f"\n{ZOOM}", {"test_public"}),
        # It takes the place of the one its base class has.
        (
            "class Square(Shape):\n",
            "    def area(self):\n        return 2\n",
            {"test_area", "test_public"},
        ),
        # Called by a name made up while running, by Python, by the library it extends.
        (
            "class Visitor:\n",
            "    def visit_leaf(self):\n        return 'leaf'\n\n",
            {"test_visit", "test_public"},
        ),
        (
            "class Square(Shape):\n",
            "    def __eq__(self, other):\n        return False\n",
            {"test_area", "test_flat"},
        ),
        (
            "class Encoder(json.JSONEncoder):\n",
            "    def default(self, o):\n        return 'made'\n",
            {"test_encoder"},
        ),
        # By a decorator from another library, when the object is made.
        (
            "    x = attr.ib(default=0)\n",
            "\n    @x.validator\n    def check(self, attribute, value):\n        assert value\n",
            {"test_point"},
        ),
        # Listed on import, by its metaclass and by what the class is given to.
        ("class Form(metaclass=Listed):\n", ZOOM, {"test_form"}),
        ("class Command:\n", ZOOM, {"test_command"}),
    ],
)
def test_a_method_that_comes(git_repo: GitRepo, after: str, added: str, expected: set[str]) -> None:
    repo = _project(
        git_repo,
        {
            "attr.py": "class ib:\n    def __init__(self, default):\n        pass\n\n"
            "    def validator(self, check):\n        return check\n\n\n"
            "def s(cls):\n    return cls\n",
            "pkg/shapes.py": SHAPES,
            "tests/test_shapes.py": "import pytest\n\nfrom pkg import shapes\n\n\n"
            "def test_area():\n    assert shapes.described(shapes.Square()) == 1\n\n\n"
            "def test_flat():\n    assert shapes.flat(shapes.Square())\n\n\n"
            "def test_visit():\n    assert shapes.Visitor().visit('leaf') == 'other'\n\n\n"
            "def test_encoder():\n    with pytest.raises(TypeError):\n"
            "        shapes.Encoder().encode(object())\n\n\n"
            "def test_point():\n    assert shapes.Point().x is not None\n\n\n"
            "def test_form():\n    assert len(shapes.Form().fields()) == 1\n\n\n"
            "def test_command():\n    assert len(shapes.Command().names()) == 1\n\n\n"
            "def test_public():\n    assert len(shapes.Record().public()) == 4\n\n\n"
            "def test_held():\n    assert shapes.Record().held() == (['kind'], 'record')\n\n\n"
            "def test_listed():\n    assert len(vars(shapes.Record)) == 8\n",
        },
    )
    repo.write("pkg/shapes.py", SHAPES.replace(after, after + added))
    # test_listed reads all that a class has, whatever the class.
    expected = expected | {"test_listed"}
    assert _reached(repo) == {f"tests/test_shapes.py::{name}" for name in expected}
