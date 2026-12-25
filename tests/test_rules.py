from pathlib import PurePosixPath

import pytest

from helpers import GitRepo, edit_line, sample_repo_with_map
from impacta.config import load_config
from impacta.engine import select
from impacta.git import ChangedFile
from impacta.rules import (
    conftest_scopes,
    full_suite_reasons,
    ini_affects_tests,
    is_in_scope,
    pyproject_affects_tests,
    setup_py_affects_tests,
)


@pytest.mark.parametrize(
    "path",
    [
        "pyproject.toml",
        "uv.lock",
        "requirements-dev.txt",
        "sub/setup.cfg",
        "pytest.ini",
        ".python-version",
    ],
)
def test_full_suite_triggers(path: str) -> None:
    assert full_suite_reasons([ChangedFile(path, "modified")]) == [
        f"{path} changed and can affect every test"
    ]


@pytest.mark.parametrize("path", ["README.md", "src/app/setup_tools.py", "docs/conf.py"])
def test_ordinary_files_do_not_trigger(path: str) -> None:
    assert full_suite_reasons([ChangedFile(path, "modified")]) == []


def test_renamed_away_trigger_counts() -> None:
    change = ChangedFile("old-requirements.md", "renamed", old_path="requirements.txt")
    assert full_suite_reasons([change])


def test_conftest_scopes() -> None:
    scopes = conftest_scopes(
        [ChangedFile("tests/unit/conftest.py", "modified"), ChangedFile("conftest.py", "added")]
    )
    assert scopes == {
        PurePosixPath("tests/unit"): "tests/unit/conftest.py",
        PurePosixPath("."): "conftest.py",
    }
    assert is_in_scope("tests/unit/test_a.py", PurePosixPath("tests/unit"))
    assert not is_in_scope("tests/other/test_b.py", PurePosixPath("tests/unit"))
    assert is_in_scope("anything/test_c.py", PurePosixPath("."))


def test_dependency_change_requires_full_suite(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    pyproject = repo.root / "pyproject.toml"
    pyproject.write_text(pyproject.read_text() + "\n[tool.pytest-other]\nflag = true\n")
    selection = select(load_config(repo.root))
    assert selection.needs_full_suite
    assert selection.full_suite_reasons == ["pyproject.toml changed and can affect every test"]


@pytest.mark.parametrize(
    ("addition", "affects"),
    [
        # A sponsor list (attrs), a linter: read by their tools, not by the tests.
        ('[[tool.sponcon.sponsors]]\ntitle = "Polar"\n', False),
        ("[tool.ruff]\nline-length = 99\n", False),
        # pytest, its plugins and the build tools: they change what the tests see.
        ('[tool.pytest-asyncio]\nmode = "auto"\n', True),
        ("[tool.setuptools]\npackages = []\n", True),
        # What the source archive holds (click, more-itertools), not what is installed.
        ('[tool.flit.sdist]\ninclude = ["docs/"]\n', False),
        ('[tool.hatch.build.targets.sdist]\ninclude = ["docs/"]\n', False),
        ('[tool.hatch.build.targets.wheel]\npackages = ["src/x"]\n', True),
        ('[tool.flit]\nmodule = "y"\nsdist = {include = ["docs/"]}\n', True),
    ],
)
def test_only_pytest_and_build_tables_of_other_tools_count(addition: str, affects: bool) -> None:
    before = '[project]\nname = "x"\n'
    assert pyproject_affects_tests(before, before + addition) is affects


def test_the_build_system_counts_until_installs_are_compared() -> None:
    before = '[build-system]\nrequires = ["hatchling"]\n[project]\nname = "x"\n'
    after = before.replace('"hatchling"', '"hatchling>=1.27"')
    assert pyproject_affects_tests(before, after)
    assert not pyproject_affects_tests(before, after, installs_checked=True)


def test_conftest_change_selects_its_directory(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    repo.write("tests/conftest.py", "import pytest\n")
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return 0")
    selection = select(load_config(repo.root))
    assert not selection.needs_full_suite
    assert len(selection.tests) == 6
    discounts = selection.explain("tests/test_discounts.py")
    assert "runs src/shop/discounts.py:9" in discounts
    assert "tests/conftest.py changed" in discounts


BEFORE = """\
[project]
name = "shop"
version = "1.0"
dependencies = ["attrs"]

[tool.ruff]
line-length = 100

[tool.pytest.ini_options]
addopts = "-q"
"""


@pytest.mark.parametrize(
    ("after", "affects"),
    [
        (BEFORE.replace('"1.0"', '"1.1"'), False),
        (BEFORE.replace("100", "120"), False),
        (BEFORE + "\n[tool.mypy]\nstrict = true\n", False),
        (BEFORE + '\n[tool.tox]\nenv_list = ["py3.13"]\n', False),
        (BEFORE.replace('["attrs"]', '["attrs", "httpx"]'), True),
        (BEFORE.replace('"-q"', '"-x"'), True),
        (BEFORE + '\n[project.entry-points.pytest11]\nshop = "shop.plugin"\n', True),
        (BEFORE + "\n[build-system]\nrequires = ['hatchling']\n", True),
        ("not = toml = at all", True),
    ],
)
def test_pyproject_changes_count_when_tests_can_see_them(after: str, affects: bool) -> None:
    assert pyproject_affects_tests(BEFORE, after) is affects


def test_full_suite_reasons_skip_a_metadata_only_pyproject_change() -> None:
    changes = [ChangedFile(path="pyproject.toml", status="modified")]
    bump = BEFORE.replace('"1.0"', '"1.1"')
    assert full_suite_reasons(changes, lambda path: (BEFORE, bump)) == []
    assert full_suite_reasons(changes) == ["pyproject.toml changed and can affect every test"]
    assert full_suite_reasons(changes, lambda path: (None, bump)) != []


def test_a_version_bump_does_not_run_the_full_suite(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    pyproject = repo.root / "pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace('"0.1.0"', '"0.2.0"'))
    selection = select(load_config(repo.root))
    assert selection.full_suite_reasons == []
    assert selection.nodeids == []


def test_a_changed_test_helper_selects_the_tests_that_import_it(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    (repo.root / "tests/helpers_shop.py").write_text("PRICE = 100\n")
    test_file = repo.root / "tests/test_money.py"
    test_file.write_text("from helpers_shop import PRICE  # noqa\n" + test_file.read_text())
    repo.commit("a test helper")
    (repo.root / "tests/helpers_shop.py").write_text("PRICE = 200\n")
    selection = select(load_config(repo.root))
    assert selection.nodeids == ["tests/test_money.py"]
    assert selection.explain("tests/test_money.py") == (
        "imports tests/helpers_shop.py, which changed",
    )


def test_declared_dependencies_count_once_installed_when_installs_are_compared() -> None:
    from impacta.rules import full_suite_reasons, pyproject_affects_tests

    before = '[project]\nname = "x"\ndependencies = ["a>=1"]\n[tool.pytest.ini_options]\nx = 1\n'
    after = before.replace("a>=1", "a>=2")
    assert pyproject_affects_tests(before, after)
    assert not pyproject_affects_tests(before, after, installs_checked=True)
    # pytest's settings still count.
    assert pyproject_affects_tests(before, after.replace("x = 1", "x = 2"), installs_checked=True)
    lock = [ChangedFile("uv.lock", "modified"), ChangedFile("requirements-dev.txt", "modified")]
    assert len(full_suite_reasons(lock)) == 2
    assert full_suite_reasons(lock, installs_checked=True) == []
    assert full_suite_reasons([ChangedFile("tox.ini", "modified")], installs_checked=True)


POETRY = """[tool.poetry]
name = "rich"
version = "14.3.2"
homepage = "https://example.org"

[tool.poetry.dependencies]
python = ">=3.8"
pygments = "^2.13.0"
"""


@pytest.mark.parametrize(
    ("after", "installs_checked", "affects"),
    [
        (POETRY.replace("14.3.2", "14.3.3"), False, False),
        (POETRY.replace("example.org", "example.com"), False, False),
        (POETRY.replace("^2.13.0", "^2.14.0"), False, True),
        (POETRY.replace("^2.13.0", "^2.14.0"), True, False),
        (
            POETRY.replace('name = "rich"', 'name = "rich"\npackages = [{include = "rich"}]'),
            True,
            True,
        ),
    ],
)
def test_poetry_metadata_does_not_affect_tests(
    after: str, installs_checked: bool, affects: bool
) -> None:
    assert pyproject_affects_tests(POETRY, after, installs_checked=installs_checked) is affects


@pytest.mark.parametrize(
    ("before", "after", "affects"),
    [
        (
            '[tool.pytest.ini_options]\nmarkers = ["slow: slow"]\n',
            '[tool.pytest.ini_options]\nmarkers = ["slow: slow", "fast: fast"]\n',
            False,
        ),
        (
            '[tool.pytest.ini_options]\nmarkers = ["slow: slow", "fast: fast"]\n',
            '[tool.pytest.ini_options]\nmarkers = ["slow: slow"]\n',
            True,
        ),
        (
            '[tool.pytest]\nmarkers = ["slow: slow"]\n',
            '[tool.pytest]\nmarkers = ["slow: slow", "fast: fast"]\n',
            False,
        ),
        (
            '[tool.pytest.ini_options]\nmarkers = ["slow: slow"]\naddopts = "-q"\n',
            '[tool.pytest.ini_options]\nmarkers = ["slow: slow", "a: b"]\naddopts = "-x"\n',
            True,
        ),
    ],
)
def test_adding_a_marker_affects_no_test(before: str, after: str, affects: bool) -> None:
    # pylint registered a marker for its new benchmarks.
    assert pyproject_affects_tests(before, after) is affects


TOX = """[tox]
envlist = py312

[testenv]
commands = pytest {posargs}
"""


@pytest.mark.parametrize(
    ("name", "before", "after", "affects"),
    [
        ("tox.ini", TOX, TOX.replace("py312", "py313"), False),
        ("tox.ini", TOX, TOX + "\n[pytest]\naddopts = -q\n", True),
        ("tox.ini", TOX + "\n[pytest]\naddopts = -q\n", TOX + "\n[pytest]\naddopts = -x\n", True),
        ("setup.cfg", "[metadata]\nversion = 1\n", "[metadata]\nversion = 2\n", False),
        (
            "setup.cfg",
            "[flake8]\nmax-line-length = 88\n",
            "[flake8]\nmax-line-length = 99\n",
            False,
        ),
        ("setup.cfg", "[tool:pytest]\naddopts = -q\n", "[tool:pytest]\naddopts = -x\n", True),
        ("setup.cfg", "[options]\npackages = a\n", "[options]\npackages = b\n", True),
        (
            "setup.cfg",
            "[options]\ninstall_requires = a\n",
            "[options]\ninstall_requires = b\n",
            True,
        ),
        ("setup.cfg", "[unknown]\nx = 1\n", "[unknown]\nx = 2\n", True),
        ("setup.cfg", "[tool:pytest\n", "[tool:pytest]\n", True),
    ],
)
def test_ini_files_count_for_what_tests_see(
    name: str, before: str, after: str, affects: bool
) -> None:
    # rich's tox.ini only lists tox environments.
    assert ini_affects_tests(name, before, after) is affects


def test_ini_dependencies_with_installs_checked() -> None:
    before, after = "[options]\ninstall_requires = a\n", "[options]\ninstall_requires = b\n"
    assert ini_affects_tests("setup.cfg", before, after, installs_checked=True) is False


SETUP = '''"""The project's distutils configuration."""

from pathlib import Path

from setuptools import setup


def _get_version():
    return Path("pkg/VERSION.txt").read_text().strip()


version = _get_version()
requirements = ["click>=7.0"]

setup(
    name="pkg",
    version=version,
    author="Ann",
    packages=["pkg"],
    entry_points={"console_scripts": ["pkg = pkg.__main__:main"]},
    python_requires=">=3.8",
    install_requires=requirements,
)
'''


@pytest.mark.parametrize(
    ("after", "installs_checked", "affects"),
    [
        (SETUP.replace('author="Ann"', 'author="Bob"'), False, False),
        (SETUP.replace("VERSION.txt", "version.txt"), False, False),
        (SETUP.replace(">=3.8", ">=3.9"), False, True),
        (SETUP.replace(">=3.8", ">=3.9"), True, False),
        (SETUP.replace("click>=7.0", "click>=8.0"), True, False),
        (SETUP.replace("click>=7.0", "click>=8.0"), False, True),
        (SETUP.replace('packages=["pkg"]', 'packages=["pkg", "pkg.sub"]'), True, True),
        (SETUP.replace("pkg.__main__:main", "pkg.cli:main"), True, True),
        (SETUP + "\nprint('built')\n", True, True),
        (SETUP.replace("setup(", "setup(\n"), True, False),
        ("setup(", True, True),
    ],
)
def test_setup_py_counts_for_what_tests_see(
    after: str, installs_checked: bool, affects: bool
) -> None:
    # cookiecutter changed its author and its oldest Python in setup.py.
    assert setup_py_affects_tests(SETUP, after, installs_checked=installs_checked) is affects


@pytest.mark.parametrize(
    ("source", "affects"),
    [
        # yamllint kept one for older tools, with pyproject.toml saying everything.
        ("# Kept for old versions\nfrom setuptools import setup\n\nsetup()\n", False),
        ("import setuptools\n\nif __name__ == '__main__':\n    setuptools.setup()\n", False),
        ("from setuptools import setup\n\nsetup(version='1.0')\n", False),
        ("from setuptools import setup\n\nsetup(packages=['pkg'])\n", True),
        ("import os\nfrom setuptools import setup\n\nsetup()\n", True),
        (SETUP, True),
    ],
)
def test_a_setup_py_that_says_nothing_can_come_and_go(source: str, affects: bool) -> None:
    assert setup_py_affects_tests(source, None) is affects
    assert setup_py_affects_tests(None, source) is affects
    assert setup_py_affects_tests(None, None)


def test_a_readme_read_with_a_with_block_is_metadata_too() -> None:
    # cookiecutter: `with open("README.md") as f: readme = f.read()` became Path.read_text.
    before = (
        "from setuptools import setup\n\n"
        "with open('README.md', encoding='utf-8') as readme_file:\n"
        "    readme = readme_file.read()\n\n"
        "setup(name='pkg', long_description=readme, packages=['pkg'])\n"
    )
    after = (
        "from pathlib import Path\nfrom setuptools import setup\n\n"
        "readme = Path('README.md').read_text(encoding='utf-8')\n\n"
        "setup(name='pkg', long_description=readme, packages=['pkg'])\n"
    )
    assert not setup_py_affects_tests(before, after.replace("from pathlib import Path\n", ""))
    assert setup_py_affects_tests(before, after.replace("['pkg']", "['pkg', 'extra']"))


def test_a_tox_ini_deleted_counts_only_for_its_pytest_section() -> None:
    from impacta.rules import ini_affects_tests

    tox = "[tox]\nenvlist = py312\n\n[testenv]\ncommands = pytest {posargs}\n"
    assert not ini_affects_tests("tox.ini", tox, None)
    assert ini_affects_tests("tox.ini", tox + "\n[pytest]\naddopts = -x\n", None)
