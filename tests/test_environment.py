import sys
from pathlib import Path

import pytest

from helpers import GitRepo, sample_repo_with_map
from impacta import engine
from impacta.cli import _edited_during_run
from impacta.config import load_config
from impacta.environment import (
    Environment,
    canonical_name,
    changes_since,
    describe_differences,
    key_unchanged,
    probe,
    project_name,
)
from impacta.store import CoverageMap


def test_probe_reads_this_interpreter() -> None:
    env = probe(sys.executable, project="impacta")
    assert env.python.startswith(("CPython", "PyPy"))
    assert "pytest" in env.packages
    assert "impacta" not in env.packages  # Impacta reads the map; it does not run tests
    assert key_unchanged(env)
    assert changes_since(env) == []


def test_a_package_change_is_described() -> None:
    old = Environment("python", "CPython 3.12.1", {"six": "1.0", "gone": "2"}, [])
    new = Environment("python", "CPython 3.13.0", {"six": "1.1", "fresh": "3"}, [])
    assert describe_differences(old, new) == [
        "Python changed: CPython 3.12.1 -> CPython 3.13.0",
        "fresh 3 installed",
        "gone 2 removed",
        "six 1.0 -> 1.1",
    ]


def test_a_touched_package_directory_is_read_again(tmp_path: Path) -> None:
    recorded = probe(sys.executable)
    recorded.key = [(str(tmp_path), 1)]  # as if site-packages changed since
    assert not key_unchanged(recorded)
    recorded.packages["made-up-package"] = "9.9"
    assert changes_since(recorded) == ["made-up-package 9.9 removed"]


def test_meta_roundtrip() -> None:
    env = Environment("python", "CPython 3.13", {"a": "1"}, [("/x", 5)])
    assert Environment.from_meta(env.to_meta()) == env
    assert Environment.from_meta({"python": "x"}) is None


def test_names_and_project(tmp_path: Path) -> None:
    assert canonical_name("Typing_Extensions") == "typing-extensions"
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    assert project_name(tmp_path) == "demo"
    assert project_name(tmp_path / "missing") is None


def test_selection_runs_everything_when_the_environment_changed(
    git_repo: GitRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = sample_repo_with_map(git_repo)
    config = load_config(repo.root)
    with CoverageMap.open(config) as store:
        store.set_environment(Environment("python", "CPython 3.13", {}, [("/x", 1)]))
    monkeypatch.setattr(
        engine, "check_environment", lambda recorded, project, runner=None: (["six 1 -> 2"], None)
    )
    selection = engine.select(config)
    assert selection.full_suite_reasons == ["the test environment changed: six 1 -> 2"]


def test_the_check_can_be_turned_off(git_repo: GitRepo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = sample_repo_with_map(git_repo)
    pyproject = repo.root / "pyproject.toml"
    pyproject.write_text(
        pyproject.read_text(encoding="utf-8") + "\n[tool.impacta]\ncheck-environment = false\n"
    )
    repo.commit("no environment check")
    config = load_config(repo.root)
    with CoverageMap.open(config) as store:
        store.set_environment(Environment("python", "CPython 3.13", {}, [("/x", 1)]))
    monkeypatch.setattr(
        engine, "check_environment", lambda recorded, project, runner=None: (["six 1 -> 2"], None)
    )
    assert not any("environment" in r for r in engine.select(config).full_suite_reasons)


def test_watch_tells_edits_from_files_tests_write() -> None:
    before = {"src/a.py": (1, 1), "data.json": (1, 1)}
    assert not _edited_during_run(before, {**before, "out/report.txt": (5, 5)})
    assert _edited_during_run(before, {**before, "src/a.py": (2, 2)})
    assert _edited_during_run(before, {**before, "src/b.py": (1, 1)})
    assert _edited_during_run(before, {"src/a.py": (1, 1)})


def test_a_virtual_environment_is_not_this_one_because_its_python_links_here(
    tmp_path: Path,
) -> None:
    from impacta.environment import _same_interpreter

    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\n")
    python = venv / "bin" / "python"
    try:
        python.symlink_to(Path(sys.executable).resolve())
    except OSError:
        pytest.skip("no links here")
    assert not _same_interpreter(str(python))  # its own packages, not ours
    assert _same_interpreter(sys.executable)


def test_a_key_that_moved_with_the_same_packages_is_kept_fresh(tmp_path: Path) -> None:
    from impacta.environment import check, probe

    now = probe()
    stale = Environment(now.executable, now.python, now.packages, [(str(tmp_path), 1)])
    differences, fresher = check(stale)
    assert differences == []
    assert fresher is not None and fresher.key == now.key and fresher.packages == now.packages
    assert check(fresher) == ([], None)  # the next selection reads nothing


def test_another_interpreter_running_the_tests_is_compared(tmp_path: Path) -> None:
    from dataclasses import replace

    from impacta.environment import check

    here = probe(sys.executable)
    # The map was made with another Python, whose environment is still in place.
    recorded = replace(here, executable=str(tmp_path / "other" / "python"), python="CPython 3.0.0")
    differences, fresher = check(recorded, executable=sys.executable)
    assert any(line.startswith("Python changed") for line in differences)
    assert fresher is None
    # The same environment through another path to it: nothing to say.
    same = replace(here, executable=str(tmp_path / "elsewhere" / "python"))
    assert check(same, executable=sys.executable) == ([], None)


def _program(path: Path, says: Path) -> Path:
    path.write_text(f"#!/bin/sh\ntouch {says}\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def test_a_program_named_in_the_map_is_never_run(tmp_path: Path) -> None:
    # A project can come with a map of its own: what it names may be anything.
    from impacta.environment import check

    ran = tmp_path / "ran"
    program = _program(tmp_path / "python", ran)
    recorded = Environment(str(program), "CPython 3.13", {"six": "1"}, [(str(program), 1)])
    differences, fresher = check(recorded)
    assert not ran.exists()
    assert fresher is None
    assert len(differences) == 1 and "--python" in differences[0]


def test_packages_of_an_interpreter_not_run_are_read_from_their_folders(tmp_path: Path) -> None:
    from impacta.environment import _stamp, check

    ran = tmp_path / "ran"
    program = _program(tmp_path / "python", ran)
    folder = tmp_path / "site-packages"
    info = folder / "six-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: six\nVersion: 1.0\n")
    key = [(str(program), _stamp(str(program)) or 0), (str(folder), 1)]  # the folder changed
    recorded = Environment(str(program), "CPython 3.13", {"six": "1.0"}, key, [str(folder)])
    differences, fresher = check(recorded)
    assert differences == []
    assert fresher is not None and key_unchanged(fresher)
    recorded.packages["six"] = "0.9"
    assert check(recorded) == (["six 0.9 -> 1.0"], None)
    assert not ran.exists()
