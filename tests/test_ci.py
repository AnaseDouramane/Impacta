from pathlib import Path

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
        "misses=0",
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
    # A data change nothing names: selection cannot see it, but a test reads the file.
    repo.write(
        "tests/test_rates.py",
        "import json\nfrom pathlib import Path\n\n\ndef test_rates_are_sane() -> None:\n"
        "    for path in Path('src/shop/data').glob('*.json'):\n"
        "        assert all(v < 50 for v in json.loads(path.read_text()).values())\n",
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
