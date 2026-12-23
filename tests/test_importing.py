"""Library code that runs while a test file, or a module it uses, is imported."""

import json
import os
import subprocess
import sys
from pathlib import Path, PurePosixPath

import pytest

from helpers import GitRepo
from impacta.importing import IMPORT_CONTEXT, ImportedCode, ImportReport, Layout

PYPROJECT = (
    "[project]\nname = 'web'\nversion = '0'\n\n"
    "[tool.impacta]\nsource-paths = ['src']\ntest-paths = ['tests']\n\n"
    "[tool.pytest.ini_options]\ntestpaths = ['tests']\npythonpath = ['src', '.']\n"
)
# route() runs when a module says @route(...), and calls check() to do it: no
# test runs check(), and nothing outside the library names it.
LIBRARY = (
    "ROUTES = {}\n\n\ndef check(path):\n    return path.strip('/')\n\n\n"
    "def route(path):\n    key = check(path)\n\n    def register(function):\n"
    "        ROUTES[key] = function\n        return function\n\n    return register\n\n\n"
    "def call(path):\n    return ROUTES[path]()\n\n\ndef double(n):\n    return n * 2\n"
)


def _run(root: Path, *command: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("IMPACTA_", "PYTEST_XDIST"))}
    out = subprocess.run(
        [sys.executable, "-m", *command], cwd=root, capture_output=True, text=True, env=env
    )
    return " ".join((out.stdout + out.stderr).split())


def _selected(root: Path) -> set[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("IMPACTA_", "PYTEST_XDIST"))}
    out = subprocess.run(
        [sys.executable, "-m", "impacta", "select", "--json"],
        cwd=root,
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    payload = json.loads(out.stdout)
    assert not payload["full_suite_reasons"]
    return {test["nodeid"] for test in payload["tests"]}


def _project(repo: GitRepo, files: dict[str, str]) -> Path:
    repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    repo.write("pyproject.toml", PYPROJECT)
    repo.write("src/web/__init__.py", "")
    repo.write("src/web/app.py", LIBRARY)
    repo.write(
        "tests/test_other.py",
        "from web.app import double\n\n\ndef test_double():\n    assert double(2) == 4\n",
    )
    for path, content in files.items():
        repo.write(path, content)
    repo.commit("web")
    return repo.root


def _build(root: Path, *args: str) -> str:
    return _run(root, "pytest", "-q", "-p", "no:cacheprovider", "--impacta", *args)


def _break(root: Path) -> None:
    app = root / "src/web/app.py"
    app.write_text(app.read_text().replace("path.strip('/')", "path.strip('-')"))


def test_code_a_test_file_runs_when_imported_selects_all_its_tests(git_repo: GitRepo) -> None:
    root = _project(
        git_repo,
        {
            "tests/test_items.py": "from web.app import call, route\n\n\n"
            "@route('/items/')\ndef items():\n    return 1\n\n\n"
            "def test_items():\n    assert call('items') == 1\n\n\n"
            "def test_plain():\n    assert items() == 1\n",
        },
    )
    assert "3 passed" in _build(root)
    _break(root)
    assert _selected(root) == {
        "tests/test_items.py::test_items",
        "tests/test_items.py::test_plain",
    }


@pytest.mark.parametrize("workers", [(), ("-n", "2")], ids=["alone", "xdist"])
def test_a_module_shared_by_test_files_counts_for_each(
    git_repo: GitRepo, workers: tuple[str, ...]
) -> None:
    root = _project(
        git_repo,
        {
            "tests/__init__.py": "",
            "tests/main.py": "from web.app import route\n\n\n"
            "@route('/items/')\ndef items():\n    return 1\n",
            "tests/routes.py": "from . import main\n",
            "tests/test_a.py": "from web.app import call\n\nfrom .main import items\n\n\n"
            "def test_a():\n    assert call('items') == items()\n",
            "tests/test_b.py": "from web.app import call\n\nfrom tests import routes\n\n\n"
            "def test_b():\n    assert routes and call('items') == 1\n",
        },
    )
    assert "3 passed" in _build(root, *workers)
    _break(root)
    assert _selected(root) == {"tests/test_a.py::test_a", "tests/test_b.py::test_b"}


def test_a_module_named_at_run_time_counts_for_every_test_that_asks(git_repo: GitRepo) -> None:
    # The first test imports the example; the second finds it loaded.
    root = _project(
        git_repo,
        {
            "examples/__init__.py": "",
            "examples/first.py": "from web.app import route\n\n\n"
            "@route('/items/')\ndef items():\n    return 1\n",
            "tests/test_examples.py": "import importlib\n\nimport pytest\n\n"
            "from web.app import call\n\n\n"
            "@pytest.fixture(name='example')\ndef get_example():\n"
            "    return importlib.import_module('examples.' + 'first')\n\n\n"
            "def test_one(example):\n    assert call('items') == 1\n\n\n"
            "def test_two(example):\n    assert call('items') == example.items()\n\n\n"
            "def test_none():\n    assert True\n",
        },
    )
    assert "4 passed" in _build(root)
    _break(root)
    assert _selected(root) == {
        "tests/test_examples.py::test_one",
        "tests/test_examples.py::test_two",
    }


def test_a_partial_run_keeps_what_other_tests_depend_on(git_repo: GitRepo) -> None:
    shared = "from web.app import call\n\nfrom .main import items\n\n\n"
    root = _project(
        git_repo,
        {
            "tests/__init__.py": "",
            "tests/main.py": "from web.app import route\n\n\n"
            "@route('/items/')\ndef items():\n    return 1\n",
            "tests/test_a.py": shared + "def test_a():\n    assert call('items') == items()\n",
            "tests/test_b.py": shared + "def test_b():\n    assert call('items') == items()\n",
        },
    )
    assert "3 passed" in _build(root)
    test_a = root / "tests/test_a.py"
    test_a.write_text(test_a.read_text() + "    assert items\n")
    assert "1 passed" in _build(root)
    _break(root)
    assert _selected(root) == {"tests/test_a.py::test_a", "tests/test_b.py::test_b"}


def test_code_a_library_runs_on_its_own_import_is_followed_by_name(git_repo: GitRepo) -> None:
    root = _project(git_repo, {})
    app = root / "src/web/app.py"
    app.write_text(
        LIBRARY + "\n\ndef clean(path):\n    return check(path)\n\n\n"
        "HOME = clean('/home/')\n\n\ndef home():\n    return HOME\n"
    )
    git_repo.write(
        "tests/test_home.py",
        "from web.app import home\n\n\ndef test_home():\n    assert home() == 'home'\n",
    )
    git_repo.commit("home")
    assert "2 passed" in _build(root)
    _break(root)
    assert _selected(root) == {"tests/test_home.py::test_home"}


def test_import_warnings_and_errors_look_the_same_while_measured(git_repo: GitRepo) -> None:
    root = _project(
        git_repo,
        {
            "src/web/old.py": "import warnings\n\nwarnings.warn('old', stacklevel=2)\n",
            "src/web/bad.py": "raise ValueError('bad')\n",
            "tests/test_warns.py": "import traceback\n\nimport pytest\n\n\n"
            "def test_warning_names_the_importer():\n"
            "    with pytest.warns(UserWarning) as seen:\n        import web.old  # noqa\n"
            "    assert seen[0].filename == __file__\n\n\n"
            "def test_traceback_has_no_import_frames():\n"
            "    with pytest.raises(ValueError) as error:\n        import web.bad  # noqa\n"
            "    files = [f.filename for f in traceback.extract_tb(error.value.__traceback__)]\n"
            "    assert len(files) == 2, files\n",
        },
    )
    assert "3 passed" in _run(root, "pytest", "-q", "-p", "no:cacheprovider")
    assert "3 passed" in _build(root)


# What blockbuster does: blocking calls made while an event loop runs raise. The
# import that fails then leaves the test waiting for ever.
NO_BLOCKING = """import asyncio
import os
import sqlite3

import pytest


def forbid(real):
    def call(*args, **kwargs):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return real(*args, **kwargs)
        raise RuntimeError("blocking call")

    return call


class Connection(sqlite3.Connection):
    execute = forbid(sqlite3.Connection.execute)
    executemany = forbid(sqlite3.Connection.executemany)


@pytest.fixture(autouse=True, scope="session")
def database():
    real = sqlite3.connect
    sqlite3.connect = lambda *args, **kwargs: real(*args, factory=Connection, **kwargs)
    yield
    sqlite3.connect = real


@pytest.fixture(autouse=True)
def no_blocking(monkeypatch):
    monkeypatch.setattr(os, "getcwd", forbid(os.getcwd))
    monkeypatch.setattr(os.path, "abspath", forbid(os.path.abspath))
"""


def test_import_in_async_code_that_forbids_blocking_calls(git_repo: GitRepo) -> None:
    root = _project(
        git_repo,
        {
            "tests/conftest.py": NO_BLOCKING,
            "src/web/late.py": "def triple(n):\n    return n * 3\n",
            "tests/test_late.py": (
                "import asyncio\n\n\nasync def work():\n    from web.late import triple\n\n"
                "    asyncio.get_running_loop()\n    return triple(2)\n\n\n"
                "def test_late():\n    assert asyncio.run(work()) == 6\n"
            ),
        },
    )
    assert "2 passed" in _build(root)
    late = root / "src/web/late.py"
    late.write_text(late.read_text().replace("n * 3", "n * 4"))
    assert _selected(root) == {"tests/test_late.py::test_late"}


def test_the_standard_library_is_first_imported_while_measured(git_repo: GitRepo) -> None:
    """Most suites import asyncio and the like from a test: the measuring must stand it."""
    git_repo.write("pyproject.toml", PYPROJECT)
    git_repo.write("src/web/__init__.py", "")
    names = (
        "asyncio",
        "concurrent.futures",
        "multiprocessing",
        "sqlite3",
        "zipfile",
        "http.server",
    )
    git_repo.write(
        "tests/test_first.py",
        "import sys\n\nHAD_ASYNCIO = 'asyncio' in sys.modules\n\n"
        + "".join(f"import {name}  # noqa\n" for name in names)
        + "\n\nasync def answer():\n    return 42\n\n\n"
        # pytest itself loads it on Python 3.14.
        "def test_first():\n    assert not HAD_ASYNCIO or sys.version_info >= (3, 14)\n"
        "    assert asyncio.run(answer()) == 42\n",
    )
    git_repo.commit("a test that imports asyncio")
    plugins = ("-p", "no:asyncio", "-p", "no:anyio", "-p", "no:cacheprovider")
    out = _run(git_repo.root, "pytest", "--impacta", *plugins)
    assert "1 passed" in out, out
    assert "not updated" not in out


@pytest.mark.parametrize(
    ("file", "expected"),
    [("/work/app/src/a.py", "src/a.py"), ("/work/lib/b.py", "../lib/b.py")],
)
def test_path_from_the_root_by_name(
    monkeypatch: pytest.MonkeyPatch, file: str, expected: str
) -> None:
    from impacta import coverage_plugin

    monkeypatch.setattr(coverage_plugin, "_root", "/work/app")
    assert coverage_plugin._from_root(file) == expected


def test_package_of_a_source_file() -> None:
    layout = Layout(sources=("src", "."), tests=("tests",))
    assert layout.package("src/web/app.py") == layout.package("src/web/sub/deep.py")
    assert layout.package("src/web/app.py") != layout.package("src/other/app.py")
    assert layout.package("docs/first.py") != layout.package("src/web/app.py")
    assert layout.package("tests/main.py") is None
    assert layout.package("src/web/tests/test_app.py") is None
    assert layout.package("src/web/conftest.py") is None
    assert Layout(sources=("src",)).package("docs/first.py") is None


def test_what_pytest_loads_itself_serves_every_test(tmp_path: Path) -> None:
    report = ImportReport()
    report.names["plugins/data.py"].add("plugins.data")
    report.names["tests/one/conftest.py"].add("conftest")
    report.loads[""].update(("plugins/data.py", "tests/one/conftest.py"))
    ran = {
        "plugins/data.py": {"src/web/app.py": b"\x02"},
        "tests/one/conftest.py": {"src/web/app.py": b"\x04"},
    }
    code = ImportedCode(tmp_path, report, ran, Layout(("src",), ("tests",)))
    app = str(PurePosixPath("src/web/app.py"))
    assert code.for_test("tests/one/test_a.py::test", ())[app] == (b"\x02", b"\x04")
    assert code.for_test("tests/two/test_b.py::test", ())[app] == (b"\x02",)


def test_modules_loaded_by_a_module_loaded_in_a_test(tmp_path: Path) -> None:
    report = ImportReport()
    report.loads["tests/test_a.py::test"].add("src/web/a.py")
    report.loads[IMPORT_CONTEXT + "src/web/a.py"].add("src/web/b.py")
    report.write(tmp_path)
    code = ImportedCode(tmp_path, ImportReport.read(tmp_path), {}, Layout())
    assert code.first_loaded("tests/test_a.py::test") == {"src/web/a.py", "src/web/b.py"}
