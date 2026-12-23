import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from helpers import GitRepo, edit_line, sample_repo_with_map
from impacta.ci import run_ci
from impacta.cli import app
from impacta.config import load_config

ACTION = Path(__file__).parents[1] / "action.yml"


def test_action_metadata_is_valid() -> None:
    action = yaml.safe_load(ACTION.read_text())
    assert action["runs"]["using"] == "composite"
    assert {"base", "pytest-args", "working-directory"} <= set(action["inputs"])
    commands = " ".join(step.get("run", "") for step in action["runs"]["steps"])
    assert "impacta ci run" in commands


def test_action_scripts_do_not_contain_inputs() -> None:
    """An input pasted into a script could run a command; it must come as a variable."""
    for step in yaml.safe_load(ACTION.read_text(encoding="utf-8"))["runs"]["steps"]:
        assert "${{ inputs." not in step.get("run", ""), step["name"]


@pytest.mark.skipif(sys.platform == "win32", reason="bash may be the one of WSL")
def test_action_passes_inputs_as_they_are(tmp_path: Path) -> None:
    steps = yaml.safe_load(ACTION.read_text(encoding="utf-8"))["runs"]["steps"]
    step = next(s for s in steps if s.get("id") == "run")
    impacta = tmp_path / "impacta"
    impacta.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\" > received\n", encoding="utf-8")
    impacta.chmod(0o755)
    inputs = {
        "base": "$(touch hacked)",
        "mode": 'auto"; touch hacked; "',
        "shard": "1",
        "shards": "2",
        "pytest-args": "-x -k 'a or b' \"$(touch hacked)\" ; touch hacked",
    }
    env = {
        name: inputs[value.split("inputs.")[1].rstrip(" }")] for name, value in step["env"].items()
    }
    path = os.pathsep.join([str(tmp_path), str(Path(sys.executable).parent), os.environ["PATH"]])
    subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]],
        cwd=tmp_path,
        env={**os.environ, **env, "PATH": path, "RUNNER_TEMP": str(tmp_path)},
        check=True,
    )
    received = (tmp_path / "received").read_text(encoding="utf-8").splitlines()
    assert received[:6] == ["ci", "run", "--base", inputs["base"], "--mode", inputs["mode"]]
    assert received[received.index("--") + 1 :] == [
        "-x",
        "-k",
        "a or b",
        "$(touch hacked)",
        ";",
        "touch",
        "hacked",
    ]
    assert not (tmp_path / "hacked").exists()


def test_run_ci_runs_selected_tests(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return 1")
    result = run_ci(load_config(repo.root), "HEAD", mode="selected", env={})
    assert result.mode == "selected"
    assert result.report is not None
    assert result.report.failed == 1
    assert result.exit_code == 1


def test_run_ci_with_nothing_to_do(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    result = run_ci(load_config(repo.root), "HEAD", mode="selected", env={})
    assert result.report is None
    assert result.exit_code == 0
    assert result.notes == ["no tests affected since HEAD"]


def test_ci_run_command(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    edit_line(
        repo.root / "src/shop/discounts.py", 9, "    return max(0, cents - to_cents(amount) + 0)"
    )
    result = CliRunner().invoke(
        app, ["ci", "run", "--project", str(repo.root), "--mode", "selected", "--base", "HEAD"]
    )
    assert result.exit_code == 0, result.output
    assert "1 passed" in result.output


def test_outputs_are_written_for_github(git_repo: GitRepo, tmp_path: Path) -> None:
    repo = sample_repo_with_map(git_repo)
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return 1")
    output = tmp_path / "github_output"
    run_ci(load_config(repo.root), "HEAD", mode="selected", env={"GITHUB_OUTPUT": str(output)})
    lines = output.read_text().splitlines()
    assert lines == [
        "mode=selected",
        "selected=1",
        "ran=1",
        "failed=1",
        "map-rebuilt=false",
        "misses=",
    ]


def test_full_runs_mark_the_map_for_caching(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    repo.write("requirements.txt", "requests\n")
    result = run_ci(load_config(repo.root), "HEAD", mode="selected", env={})
    assert result.mode == "full"
    assert result.map_rebuilt
    assert result.outputs()["map-rebuilt"] == "true"


def test_action_caches_the_map_per_commit() -> None:
    steps = yaml.safe_load(ACTION.read_text())["runs"]["steps"]
    restore = next(s for s in steps if s.get("uses", "").startswith("actions/cache/restore"))
    save = next(s for s in steps if s.get("uses", "").startswith("actions/cache/save"))
    assert restore["with"]["key"] == save["with"]["key"]
    assert "github.sha" in save["with"]["key"]
    assert "map-rebuilt" in save["if"]


def test_resolve_base(git_repo: GitRepo, tmp_path: Path) -> None:
    from impacta.ci import resolve_base

    repo = git_repo
    repo.write("a.py", "A = 1\n")
    first = repo.commit("first")
    assert resolve_base(repo.root, "auto", {}) == "HEAD"
    repo.write("a.py", "A = 2\n")
    repo.commit("second")
    assert resolve_base(repo.root, "auto", {}) == "HEAD~1"
    assert resolve_base(repo.root, "v1.0", {}) == "v1.0"

    # A pull request branch off main, with main moving on in the meantime.
    remote = tmp_path / "remote.git"
    repo.git("clone", "--quiet", "--bare", str(repo.root), str(remote))
    repo.git("remote", "add", "origin", str(remote))
    repo.git("checkout", "--quiet", "-b", "feature", first)
    repo.write("b.py", "B = 1\n")
    repo.commit("feature work")
    env = {"GITHUB_EVENT_NAME": "pull_request", "GITHUB_BASE_REF": "main"}
    assert resolve_base(repo.root, "auto", env) == first


def test_pull_request_selects_only_its_own_changes(git_repo: GitRepo, tmp_path: Path) -> None:
    repo = sample_repo_with_map(git_repo)
    main = repo.git("rev-parse", "HEAD")
    remote = tmp_path / "remote.git"
    repo.git("clone", "--quiet", "--bare", str(repo.root), str(remote))
    repo.git("remote", "add", "origin", str(remote))
    repo.git("fetch", "--quiet", "origin")
    repo.git("checkout", "--quiet", "-b", "feature", main)
    edit_line(
        repo.root / "src/shop/discounts.py", 9, "    return max(0, cents - to_cents(amount) + 0)"
    )
    repo.commit("tweak")
    env = {"GITHUB_EVENT_NAME": "pull_request", "GITHUB_BASE_REF": "main"}
    result = run_ci(load_config(repo.root), env=env)
    assert result.base == main
    assert result.selection is not None
    assert result.selection.nodeids == ["tests/test_discounts.py::test_apply_fixed_never_negative"]


def test_choose_mode() -> None:
    import pytest

    from impacta.ci import choose_mode

    assert choose_mode("auto", {"GITHUB_EVENT_NAME": "pull_request"}) == "selected"
    for event in ("push", "merge_group", "schedule", "workflow_dispatch"):
        assert choose_mode("auto", {"GITHUB_EVENT_NAME": event}) == "full"
    assert choose_mode("auto", {}) == "full"
    assert choose_mode("selected", {"GITHUB_EVENT_NAME": "schedule"}) == "selected"
    with pytest.raises(ValueError, match="mode"):
        choose_mode("sometimes", {})


def test_nightly_runs_the_full_suite_and_rebuilds_the_map(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    edit_line(
        repo.root / "src/shop/discounts.py", 9, "    return max(0, cents - to_cents(amount) + 0)"
    )
    repo.commit("tweak")
    result = run_ci(load_config(repo.root), env={"GITHUB_EVENT_NAME": "schedule"})
    assert result.mode == "full"
    assert result.report is not None and result.report.ran == 11
    assert result.map_rebuilt


def test_ci_run_rejects_unknown_modes(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    result = CliRunner().invoke(app, ["ci", "run", "--project", str(repo.root), "--mode", "x"])
    assert result.exit_code == 2


def test_full_run_reports_what_selection_would_miss(git_repo: GitRepo) -> None:
    from impacta.ci import MISSES_FILE

    repo = sample_repo_with_map(git_repo)
    # A data change nothing names, read below Python's open(): selection cannot see it.
    repo.write(
        "tests/test_rates.py",
        "import json\nimport subprocess\nimport sys\n\n\ndef test_rates_are_sane() -> None:\n"
        "    code = 'import glob, io; print(*(io.FileIO(p).read() for p in "
        'glob.glob("src/shop/data/*.json")))\'\n'
        "    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True)\n"
        "    assert '99' not in out.stdout\n",
    )
    repo.commit("rates test")
    from helpers import build_map

    build_map(repo)
    (repo.root / "src/shop/data/tax_rates.json").write_text('{"IT": 99, "FR": 20, "DE": 19}\n')
    repo.commit("bad rate")
    result = run_ci(load_config(repo.root), env={"GITHUB_EVENT_NAME": "push"})
    assert result.mode == "full"
    assert result.would_select is not None
    assert "tests/test_rates.py::test_rates_are_sane" in result.misses
    saved = (load_config(repo.root).store_path / MISSES_FILE).read_text()
    assert "test_rates_are_sane" in saved


def test_find_misses() -> None:
    from impacta.ci import find_misses
    from impacta.engine import EngineSelection
    from impacta.select import SelectedTest

    would = EngineSelection(tests=[SelectedTest("tests/test_a.py", ("x",))])
    assert find_misses(would, ["tests/test_a.py::t1", "tests/test_b.py::t2"]) == [
        "tests/test_b.py::t2"
    ]
    full = EngineSelection(full_suite_reasons=["deps"])
    assert find_misses(full, ["tests/test_b.py::t2"]) == []


def _dynamic_import_repo(repo: GitRepo) -> GitRepo:
    """A function reached only through a dynamic import, which no import graph sees."""
    repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    repo.write(
        "pyproject.toml",
        '[project]\nname = "pkg"\nversion = "0"\n[tool.pytest.ini_options]\npythonpath = ["."]\n',
    )
    repo.write("pkg/__init__.py", "")
    repo.write("pkg/plugins.py", "def value():\n    return 1\n")
    repo.write(
        "tests/test_dyn.py",
        "import importlib\n\n\ndef test_dynamic():\n"
        '    assert importlib.import_module("pkg." + "plugins").value() == 1\n',
    )
    repo.commit("dynamic import")
    return repo


def test_pull_request_without_a_map_runs_everything(git_repo: GitRepo) -> None:
    repo = _dynamic_import_repo(git_repo)
    repo.write("pkg/plugins.py", "def value():\n    return 2\n")
    repo.commit("break the plugin")
    result = run_ci(load_config(repo.root), "HEAD~1", mode="selected", env={})
    assert result.mode == "full"
    assert result.report is not None and result.report.failed == 1
    assert result.exit_code == 1
    assert result.outputs()["misses"] == ""  # nothing was there to check


def test_pull_request_with_a_damaged_map_runs_everything(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    (repo.root / ".impacta" / "map.sqlite").write_bytes(b"not a database" * 100)
    for leftover in (repo.root / ".impacta").glob("map.sqlite-*"):
        leftover.unlink()
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return 1")
    result = run_ci(load_config(repo.root), "HEAD", mode="selected", env={})
    assert result.mode == "full"
    assert result.exit_code == 1


def test_a_whole_suite_without_a_test_is_a_failure(git_repo: GitRepo) -> None:
    # A test folder renamed by mistake: pytest says so with exit code 5, and so do we.
    git_repo.write("pyproject.toml", '[tool.pytest.ini_options]\npythonpath = ["src"]\n')
    git_repo.write("src/shop/__init__.py", "")
    git_repo.write("tests/check_shop.py", "def test_a():\n    assert True\n")
    git_repo.commit("no test file")
    config = load_config(git_repo.root)
    result = run_ci(config, "HEAD", mode="full", env={})
    assert result.exit_code == 5
    assert result.report is not None and result.report.verdict == "no test was collected"
