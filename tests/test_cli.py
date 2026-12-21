import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from helpers import GitRepo, edit_line, sample_repo_with_map
from impacta import __version__
from impacta.cli import app

runner = CliRunner()


def test_version_flag() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"impacta {__version__}"


def test_short_version_flag() -> None:
    result = runner.invoke(app, ["-V"])
    assert result.exit_code == 0
    assert __version__ in result.output


def test_help_lists_tagline() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "Run only the tests your change affects." in result.output


def test_module_entrypoint() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "impacta", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert result.stdout.strip() == f"impacta {__version__}"


def test_verbosity_flags_are_accepted() -> None:
    assert runner.invoke(app, ["-vv", "--version"]).exit_code == 0
    assert runner.invoke(app, ["--quiet", "--version"]).exit_code == 0


def test_graph_command_json(sample_project: Path) -> None:
    result = runner.invoke(app, ["graph", "shop.money", "--project", str(sample_project), "--json"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert report["module"] == "shop.money"
    assert report["imported_by"] == ["shop.catalog", "shop.checkout", "shop.discounts"]
    assert report["tests"] == [
        "tests/test_cart.py",
        "tests/test_catalog.py",
        "tests/test_checkout.py",
        "tests/test_discounts.py",
        "tests/test_money.py",
    ]


def test_graph_command_accepts_file_paths(sample_project: Path) -> None:
    result = runner.invoke(
        app, ["graph", "src/shop/checkout.py", "--project", str(sample_project), "--json"]
    )
    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert report["module"] == "shop.checkout"
    assert report["type_checking_imports"] == ["shop.cart"]


def test_graph_command_human_output(sample_project: Path) -> None:
    result = runner.invoke(app, ["graph", "shop.config", "--project", str(sample_project)])
    assert result.exit_code == 0, result.output
    assert "Imported by (1)" in result.output
    assert "tests/test_checkout.py" in result.output


def test_graph_command_suggests_close_matches(sample_project: Path) -> None:
    result = runner.invoke(app, ["graph", "shop.mony", "--project", str(sample_project)])
    assert result.exit_code == 2
    assert "shop.money" in result.output


def test_map_build_and_status(sample_project: Path) -> None:
    result = runner.invoke(app, ["map", "build", "--project", str(sample_project)])
    assert result.exit_code == 0, result.output
    assert "11 tests" in result.output

    status = runner.invoke(app, ["map", "status", "--project", str(sample_project), "--json"])
    assert status.exit_code == 0, status.output
    report = json.loads(status.output)
    assert report["tests"] == 11
    assert report["modified_files"] == []


def test_map_build_passes_extra_arguments_to_pytest(sample_project: Path) -> None:
    result = runner.invoke(
        app, ["map", "build", "--project", str(sample_project), "--", "-k", "money"]
    )
    assert result.exit_code == 0, result.output
    assert "2 tests" in result.output


def test_map_status_without_map(sample_project: Path) -> None:
    result = runner.invoke(app, ["map", "status", "--project", str(sample_project)])
    assert result.exit_code == 1
    assert "impacta map build" in result.output


def test_map_status_human_output(sample_project: Path) -> None:
    runner.invoke(app, ["map", "build", "--project", str(sample_project)])
    money = sample_project / "src/shop/money.py"
    money.write_text(money.read_text(encoding="utf-8") + "\n")
    result = runner.invoke(app, ["map", "status", "--project", str(sample_project)])
    assert "Changed since the map was built (1): src/shop/money.py" in result.output


def test_select_command(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return 0")
    args = ["select", "--project", str(repo.root)]

    human = runner.invoke(app, args)
    assert human.exit_code == 0, human.output
    assert "1 test(s) to run" in human.output
    assert "runs src/shop/discounts.py:9" in human.output

    paths = runner.invoke(app, [*args, "--paths-only"])
    assert paths.output.split() == ["tests/test_discounts.py::test_apply_fixed_never_negative"]

    data = json.loads(runner.invoke(app, [*args, "--json"]).output)
    assert data["strategy"] == "coverage+static"
    assert data["changed_files"] == ["src/shop/discounts.py"]


def test_select_command_full_suite(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    repo.write("requirements.txt", "requests\n")
    result = runner.invoke(app, ["select", "--project", str(repo.root)])
    assert "Run the full suite" in result.output
    paths = runner.invoke(app, ["select", "--project", str(repo.root), "--paths-only"])
    assert paths.output == ""


def test_select_command_bad_base(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    result = runner.invoke(app, ["select", "--project", str(repo.root), "--base", "nope"])
    assert result.exit_code == 2


@pytest.mark.parametrize("command", [["select"], ["run"], ["ci", "run"]])
@pytest.mark.parametrize("with_map", [True, False])
def test_base_cannot_be_a_git_option(git_repo: GitRepo, command: list[str], with_map: bool) -> None:
    repo = sample_repo_with_map(git_repo)
    if not with_map:
        shutil.rmtree(repo.root / ".impacta")
    victim = repo.write("notes.txt", "keep me")
    base = f"--output={victim.as_posix()}"
    result = runner.invoke(app, [*command, "--project", str(repo.root), "--base", base])
    assert result.exit_code == 2, result.output
    assert "not a git ref" in result.output
    assert victim.read_text(encoding="utf-8") == "keep me"


def test_ci_run_command_bad_base(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    args = ["ci", "run", "--project", str(repo.root), "--mode", "selected", "--base", "nope"]
    result = runner.invoke(app, args)
    assert result.exit_code == 2, result.output
    assert "nope" in result.output


def test_run_command_runs_affected_tests_and_updates_map(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    edit_line(
        repo.root / "src/shop/discounts.py", 9, "    return max(0, cents - to_cents(amount) - 0)"
    )
    result = runner.invoke(app, ["run", "--project", str(repo.root)])
    assert result.exit_code == 0, result.output
    assert "Running 1 test(s)" in result.output
    assert "1 passed" in result.output
    status = json.loads(
        runner.invoke(app, ["map", "status", "--project", str(repo.root), "--json"]).output
    )
    # The map moved forward with the run: nothing is owed, nothing differs.
    assert status["modified_files"] == []
    assert status["pending"] == 0
    again = runner.invoke(app, ["run", "--project", str(repo.root)])
    assert "No tests affected by changes since the last recorded run." in again.output


def test_run_command_propagates_failures(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    edit_line(repo.root / "src/shop/money.py", 2, "    return 0")
    result = runner.invoke(app, ["run", "--project", str(repo.root), "--", "-x"])
    assert result.exit_code == 1
    assert "failed" in result.output


def test_run_command_with_nothing_to_do(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    result = runner.invoke(app, ["run", "--project", str(repo.root)])
    assert result.exit_code == 0
    assert "No tests affected" in result.output


def test_run_command_full_suite_rebuilds_map(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    repo.write("requirements.txt", "requests\n")
    result = runner.invoke(app, ["run", "--project", str(repo.root)])
    assert result.exit_code == 0, result.output
    assert "Running the full suite" in result.output
    assert "11 passed" in result.output


def test_select_command_with_budget(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    edit_line(repo.root / "src/shop/money.py", 2, "    return int(amount * 100)")
    result = runner.invoke(app, ["select", "--project", str(repo.root), "--budget", "0"])
    assert result.exit_code == 0, result.output
    assert "left out to fit the budget" in result.output


def test_mcp_command_is_documented() -> None:
    result = runner.invoke(app, ["mcp", "--help"])
    assert result.exit_code == 0
    assert "Start the MCP server on stdio" in result.output


def test_mcp_command_without_the_extra(
    sample_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "impacta.mcp_server", None)
    result = runner.invoke(app, ["mcp", "--project", str(sample_project)])
    assert result.exit_code == 1
    command = 'pip install "impacta[mcp] @ git+https://github.com/AnaseDouramane/Impacta.git"'
    assert command in result.output


def test_run_ignores_selected_tests_that_no_longer_exist(git_repo: GitRepo) -> None:
    from impacta.config import load_config
    from impacta.engine import EngineSelection
    from impacta.runs import run_selection
    from impacta.select import SelectedTest

    repo = sample_repo_with_map(git_repo)
    selection = EngineSelection(
        tests=[
            SelectedTest("tests/test_money.py::test_gone", ("deleted since",)),
            SelectedTest("tests/test_money.py::test_format_price", ("changed",)),
        ]
    )
    report = run_selection(load_config(repo.root), selection)
    assert report.exit_code == 0
    assert report.passed == 1
