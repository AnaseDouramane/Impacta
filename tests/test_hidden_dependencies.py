"""Tests that depend on a change through something other than the code they run.

Each case is one an outside review found selection missed: a data file reached
by a path built at run time, a folder walked for cases, a renamed file, a name
read through getattr, a docstring a test compares, __all__, module state a
changed function modifies, a renamed module loaded by name.
"""

import shutil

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
