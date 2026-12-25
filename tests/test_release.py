"""A new release number selects the tests that can tell it from the old one."""

import pytest

from helpers import GitRepo, build_map
from impacta.config import load_config
from impacta.engine import select
from impacta.release import new_release

INIT = '"""A package."""\n\n__version__ = "1.4.0"\n'

LIBRARY = """\
import functools
import sys

import pkg
from pkg import __version__

AGENT = f"pkg/{__version__}"


def send(out):
    out.write(AGENT)


def headers():
    return {"User-Agent": AGENT}


def is_new():
    return __version__ > "1.3"


def major():
    return int(pkg.__version__.split(".")[0])


def check(number):
    if number.startswith("1"):
        return "old"
    return "new"


def kind():
    return check(__version__)


def show(out):
    print("version", __version__, file=out)


@functools.lru_cache
def label():
    return "v" + __version__


class Client:
    def __init__(self):
        self.version = __version__

    def ping(self):
        return "pong"
"""

TESTS = """\
import io
from pathlib import Path

import pkg
from pkg.use import Client, headers, is_new, kind, label, major, send, show


def test_send():
    out = io.StringIO()
    send(out)
    assert out.getvalue()


def test_show():
    show(io.StringIO())


def test_headers():
    assert "User-Agent" in headers()


def test_is_new():
    assert is_new()


def test_major():
    assert major() == 1


def test_kind():
    assert kind() == "old"


def test_label():
    assert label()


def test_label_again():
    assert label().startswith("v")


def test_ping():
    assert Client().ping() == "pong"


def test_client():
    assert Client().version.count(".") == 2


def test_constant():
    assert pkg.__version__.count(".") == 2


def test_file():
    assert Path("tests/seen.txt").read_text()


def test_other_file():
    assert Path("tests/other.txt").read_text()
"""


def _project(repo: GitRepo, files: dict[str, str]) -> GitRepo:
    repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    repo.write(
        "pyproject.toml",
        '[project]\nname = "pkg"\nversion = "0"\n'
        '[tool.pytest.ini_options]\npythonpath = ["."]\ntestpaths = ["tests"]\n',
    )
    repo.write("pkg/__init__.py", INIT)
    for path, text in files.items():
        repo.write(path, text)
    repo.commit("project")
    build_map(repo)
    return repo


def _selected(repo: GitRepo) -> set[str]:
    return {t.path.split("::", 1)[-1] for t in select(load_config(repo.root)).tests}


def test_who_can_tell_the_new_number(git_repo: GitRepo) -> None:
    repo = _project(
        git_repo,
        {
            "pkg/use.py": LIBRARY,
            "tests/test_use.py": TESTS,
            "tests/test_says.py": "def test_says():\n    assert '1.4.0' != 'x'\n",
            "tests/seen.txt": "pkg 1.4.0\n",
            "tests/other.txt": "pkg\n",
        },
    )
    repo.write("pkg/__init__.py", INIT.replace("1.4.0", "1.5.0"))
    assert _selected(repo) == {
        *("test_headers", "test_is_new", "test_major", "test_kind"),
        *("test_label", "test_label_again", "test_client", "test_constant"),
        *("test_file", "tests/test_says.py"),
    }


def test_a_number_the_code_looks_into_on_import(git_repo: GitRepo) -> None:
    files = {
        "pkg/use.py": "from pkg import __version__\n\nNEW = __version__ > '1.3'\n\n\n"
        "def new():\n    return NEW\n\n\ndef old():\n    return False\n",
        "tests/test_use.py": "from pkg.use import new, old\n\n\n"
        "def test_new():\n    assert new()\n\n\ndef test_old():\n    assert not old()\n",
    }
    repo = _project(git_repo, files)
    repo.write("pkg/__init__.py", INIT.replace("1.4.0", "1.2.0"))
    assert "test_new" in _selected(repo)


def test_more_than_a_release_is_followed_like_any_change(git_repo: GitRepo) -> None:
    files = {
        "pkg/use.py": "from pkg import LIMIT\n\n\ndef limit():\n    return LIMIT\n",
        "pkg/__init__.py": INIT + "LIMIT = 3\n",
        "tests/test_use.py": "from pkg.use import limit\n\n\n"
        "def test_limit():\n    assert limit() == 3\n",
    }
    repo = _project(git_repo, files)
    repo.write("pkg/__init__.py", INIT.replace("1.4.0", "1.5.0") + "LIMIT = 4\n")
    assert "test_limit" in _selected(repo)


@pytest.mark.parametrize(
    ("before", "after", "found"),
    [
        ('__version__ = "1.0"\n', '__version__ = "1.1"\n', {"__version__": "1.0"}),
        ('VERSION: str = "1.0.dev1"\n', 'VERSION: str = "1.0"\n', {"VERSION": "1.0.dev1"}),
        ("version_info = (1, 0, 0)\n", "version_info = (1, 1, 0)\n", {"version_info": "1.0.0"}),
        ('__version__ = "1.0"\n', '__version__ = "1.0"  # same\n', None),
        ('__version__ = "1.0"\n', "__version__ = read()\n", None),
        ('__version__ = "1.0"\n', '__version__ = "next"\n', None),
        ('LIMIT = "1.0"\n', 'LIMIT = "1.1"\n', None),
        ('__version__ = "1.0"\nX = 1\n', '__version__ = "1.1"\nX = 2\n', None),
        ('__version__ = "1.0"\n', '__version__ = "1.1"\nimport os\n', None),
        ('__version__ = "1.0"\n', "__version__ = (\n", None),
    ],
)
def test_what_a_release_is(before: str, after: str, found: dict[str, str] | None) -> None:
    assert new_release(before, after) == found
