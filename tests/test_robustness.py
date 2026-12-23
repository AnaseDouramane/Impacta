"""What a run says and does when something around it is wrong or missing."""

from __future__ import annotations

import re
import shutil
import sqlite3

import pytest
from typer.testing import CliRunner

from helpers import GitRepo, edit_line, record_map
from impacta.ci import run_ci
from impacta.cli import app
from impacta.config import ConfigError, load_config
from impacta.engine import select
from impacta.ordering import LastRun
from impacta.results import TestResult
from impacta.runs import RunReport, run_selection, settle

runner = CliRunner()

PYPROJECT = (
    '[project]\nname = "shop"\nversion = "0"\n'
    '[tool.pytest.ini_options]\npythonpath = ["src"]\ntestpaths = ["tests"]\n'
)


@pytest.fixture
def repo(git_repo: GitRepo) -> GitRepo:
    git_repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    git_repo.write("pyproject.toml", PYPROJECT)
    git_repo.write("src/shop/__init__.py")
    git_repo.write("src/shop/m.py", "def f():\n    return 1\n")
    git_repo.write(
        "tests/conftest.py",
        "import pytest\nfrom shop.m import f\n\n\n@pytest.fixture\ndef value():\n    return f()\n",
    )
    git_repo.write("tests/test_a.py", "def test_a(value):\n    assert value == 1\n")
    for name in "bcd":
        git_repo.write(f"tests/test_{name}.py", f"def test_{name}():\n    assert True\n")
    git_repo.commit("shop")
    return git_repo


def _select(repo: GitRepo, *args: str) -> tuple[int, str]:
    result = runner.invoke(app, ["select", "--project", str(repo.root), *args])
    # On GitHub Actions errors are in color, which splits words like --option.
    return result.exit_code, re.sub(r"\x1b\[[\d;]*m", "", result.output)


def test_a_run_without_a_map_runs_everything(repo: GitRepo) -> None:
    # The change is reached through a fixture, which imports alone may not show.
    edit_line(repo.root / "src/shop/m.py", 2, "    return 1 + 1")
    selection = select(load_config(repo.root))
    assert selection.without_map
    assert settle(selection)
    assert selection.needs_full_suite
    report = run_selection(load_config(repo.root), select(load_config(repo.root)))
    assert (report.ran, report.failed) == (4, 1)


def test_selecting_without_a_map_says_so(repo: GitRepo) -> None:
    code, output = _select(repo)
    assert code == 0
    assert "map" in output


def test_parallel_jobs_without_a_map_share_the_suite(repo: GitRepo) -> None:
    config = load_config(repo.root)
    ran = []
    for index in (1, 2):
        shutil.rmtree(config.store_path, ignore_errors=True)
        result = run_ci(config, "HEAD", mode="selected", env={}, shard_index=index, shards=2)
        ran.append(result.report.ran if result.report else 0)
    assert sum(ran) == 4
    assert all(ran)


@pytest.mark.parametrize("args", [["--base", "nope"], ["--base", "--output=x"]])
def test_a_bad_ref_is_a_plain_message(repo: GitRepo, args: list[str]) -> None:
    record_map(repo)
    code, output = _select(repo, *args)
    assert code == 2
    assert "Traceback" not in output
    assert args[1] in output


def test_an_unknown_setting_is_a_plain_message(repo: GitRepo) -> None:
    repo.write("pyproject.toml", PYPROJECT + "[tool.impacta]\nfoo = 1\n")
    code, output = _select(repo)
    assert code == 2
    assert "foo" in output
    assert "Traceback" not in output


def test_a_file_where_the_map_folder_goes(repo: GitRepo) -> None:
    repo.write(".impacta", "mine")
    with pytest.raises(ConfigError, match="is a file"):
        load_config(repo.root)
    assert (repo.root / ".impacta").read_text() == "mine"


@pytest.mark.parametrize("damage", ["other bytes", "cut short", "empty", "newer"])
def test_a_damaged_map_is_made_again(repo: GitRepo, damage: str) -> None:
    record_map(repo)
    path = load_config(repo.root).map_path
    if damage == "newer":
        connection = sqlite3.connect(path)
        with connection:
            connection.execute("UPDATE meta SET value = '999' WHERE key = 'schema_version'")
        connection.close()
    else:
        content = path.read_bytes()
        broken = {"other bytes": b"junk" * 999, "cut short": content[:9000], "empty": b""}
        path.write_bytes(broken[damage])
    edit_line(repo.root / "src/shop/m.py", 2, "    return 1 + 1")
    config = load_config(repo.root)
    report = run_selection(config, select(config))
    assert (report.ran, report.failed) == (4, 1)


def test_a_run_that_did_not_complete_is_not_a_pass() -> None:
    assert RunReport(0, full_suite=False, passed=3).verdict == "all passed"
    assert RunReport(1, full_suite=False, passed=1, failed=2).verdict == "2 failed"
    assert "did not complete" in RunReport(2, full_suite=False).verdict
    assert RunReport(5, full_suite=True).verdict == "no test was collected"
    assert RunReport(0, full_suite=False).verdict == "no test ran"


def test_a_group_of_tests_is_not_mixed_with_names_that_begin_alike() -> None:
    results = {
        "t.py::test_a[1]": TestResult("passed", 1.0),
        "t.py::test_a[2]": TestResult("passed", 2.0),
        "t.py::test_a_long": TestResult("failed", 9.0),
        "t.py::C::test_b": TestResult("passed", 4.0),
        "t.pyi::x": TestResult("failed", 50.0),
    }
    last = LastRun(results)
    assert last.summarize("t.py::test_a")[1] == 3.0
    assert last.summarize("t.py::C")[1] == 4.0
    assert last.summarize("t.py")[1] == 16.0


def test_code_outside_the_source_folder_is_followed(repo: GitRepo) -> None:
    assert load_config(repo.root).source_paths == ("src",)
    repo.write("tools/gen.py", "def g():\n    return 1\n")
    assert load_config(repo.root).source_paths == ("src", ".")


def test_scripts_of_the_project_are_not_code_to_follow(repo: GitRepo) -> None:
    repo.write("noxfile.py", "x = 1\n")
    repo.write(".hidden/a.py", "x = 1\n")
    repo.write("env/pyvenv.cfg", "")
    repo.write("env/lib/a.py", "x = 1\n")
    assert load_config(repo.root).source_paths == ("src",)
