"""Changes to test code outside the tests: helpers, fixtures, conftest.py.

The map measures test code too, so it knows which tests ran a changed helper
or fixture line, even a fixture set up once for the whole session.
"""

from pathlib import Path

import pytest

from helpers import GitRepo, build_map, copy_sample_project
from impacta.config import load_config
from impacta.engine import select

CONFTEST = """\
import pytest

from shop.money import to_cents


@pytest.fixture(scope="session")
def rate():
    value = 2
    return value


@pytest.fixture
def price():
    cents = to_cents(1.5)
    return cents
"""

TEST_CODE = """\
import pytest

LIMIT = 3
skip_never = pytest.mark.skipif(LIMIT > 5, reason="never")


class Counter:
    def __init__(self):
        self.n = 0

    def bump(self):
        self.n += 1
        return self.n


def test_counter():
    assert Counter().bump() == 1


@skip_never
def test_limit():
    assert LIMIT == 3


def test_rate(rate):
    assert rate == 2


def test_price(price):
    assert price == 150


def test_other_rate(rate):
    assert rate * 2 == 4
"""


@pytest.fixture
def repo(git_repo: GitRepo) -> GitRepo:
    copy_sample_project(git_repo.root / "_sample")
    for item in (git_repo.root / "_sample").iterdir():
        item.rename(git_repo.root / item.name)
    (git_repo.root / "_sample").rmdir()
    git_repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    git_repo.write("tests/conftest.py", CONFTEST)
    git_repo.write("tests/test_code.py", TEST_CODE)
    git_repo.commit("project with test code")
    build_map(git_repo)
    return git_repo


def replace(root: Path, path: str, old: str, new: str) -> None:
    file = root / path
    text = file.read_text()
    assert old in text
    file.write_text(text.replace(old, new, 1))


def selected(repo: GitRepo) -> set[str]:
    return set(select(load_config(repo.root)).nodeids)


def test_a_helper_method_selects_the_tests_that_call_it(repo: GitRepo) -> None:
    replace(repo.root, "tests/test_code.py", "        self.n += 1\n", "        self.n += 2\n")
    assert selected(repo) == {"tests/test_code.py::test_counter"}


def test_a_session_fixture_selects_every_test_that_uses_it(repo: GitRepo) -> None:
    replace(repo.root, "tests/conftest.py", "    value = 2\n", "    value = 3\n")
    # Set up once, inside the first test that needed it, yet both are selected,
    # and the rest of the directory is not.
    assert selected(repo) == {
        "tests/test_code.py::test_rate",
        "tests/test_code.py::test_other_rate",
    }


def test_a_function_fixture_selects_its_users(repo: GitRepo) -> None:
    replace(
        repo.root, "tests/conftest.py", "    cents = to_cents(1.5)\n", "    cents = to_cents(1.6)\n"
    )
    assert selected(repo) == {"tests/test_code.py::test_price"}


def test_a_module_constant_is_followed_to_its_readers(repo: GitRepo) -> None:
    replace(repo.root, "tests/test_code.py", "LIMIT = 3\n", "LIMIT = 9\n")
    assert selected(repo) == {"tests/test_code.py::test_limit"}


def test_a_mark_is_followed_to_the_tests_it_decorates(repo: GitRepo) -> None:
    replace(repo.root, "tests/test_code.py", "LIMIT > 5", "LIMIT > 1")
    assert selected(repo) == {"tests/test_code.py::test_limit"}


def test_module_level_conftest_code_runs_its_directory(repo: GitRepo) -> None:
    replace(
        repo.root,
        "tests/conftest.py",
        "from shop.money import to_cents\n",
        "from shop.money import to_cents as to_cents\n",
    )
    chosen = selected(repo)
    assert "tests/test_money.py" in chosen
    assert "tests/test_code.py" in chosen


def test_module_level_code_run_for_its_effect_runs_the_whole_file(repo: GitRepo) -> None:
    replace(
        repo.root,
        "tests/test_code.py",
        "class Counter:\n",
        "print('loading')\n\n\nclass Counter:\n",
    )
    assert selected(repo) == {"tests/test_code.py"}


def test_a_deleted_test_is_not_asked_for(repo: GitRepo) -> None:
    replace(
        repo.root,
        "tests/test_code.py",
        "def test_price(price):\n    assert price == 150\n\n\n",
        "",
    )
    assert not any("test_price" in nodeid for nodeid in selected(repo))


def test_a_test_added_after_the_map_is_selected(repo: GitRepo) -> None:
    new_test = "def test_new_rounding() -> None:\n    assert to_cents(0.005) in (0, 1)\n\n\n"
    replace(
        repo.root,
        "tests/test_money.py",
        "def test_format_price",
        f"{new_test}def test_format_price",
    )
    repo.commit("a new test")
    # Later, a change elsewhere: the map has never seen the new test run.
    (repo.root / "src/shop/money.py").write_text(
        (repo.root / "src/shop/money.py").read_text() + "\n"
    )
    assert "tests/test_money.py::test_new_rounding" in selected(repo)
