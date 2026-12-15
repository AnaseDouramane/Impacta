from pathlib import Path

import pytest

from helpers import GitRepo, copy_sample_project
from impacta.config import load_config
from impacta.coverage import read_coverage_data, run_with_coverage
from impacta.status import map_status
from impacta.store import CoverageMap


@pytest.fixture
def built(git_repo: GitRepo, tmp_path: Path) -> tuple[GitRepo, CoverageMap]:
    copy_sample_project(tmp_path / "copy")
    for item in (tmp_path / "copy").iterdir():
        item.rename(git_repo.root / item.name)
    git_repo.write(".gitignore", ".impacta/\n")
    git_repo.commit("sample project")
    config = load_config(git_repo.root)
    run = run_with_coverage(config)
    store = CoverageMap.open(config)
    store.replace_all(read_coverage_data(run.data_file, git_repo.root), git_repo.root, run.results)
    store.stamp(git_repo.root)
    return git_repo, store


def test_fresh_map(built: tuple[GitRepo, CoverageMap]) -> None:
    repo, store = built
    status = map_status(store, repo.root)
    assert status.usable
    assert status.commits_behind == 0
    assert status.tests == 11
    assert status.modified_files == status.missing_files == []
    assert status.has_baseline
    assert status.pending == 0


def test_map_behind_head(built: tuple[GitRepo, CoverageMap]) -> None:
    repo, store = built
    repo.write("src/shop/money.py", (repo.root / "src/shop/money.py").read_text() + "\nX = 1\n")
    repo.commit("one")
    repo.write("README.md", "changed\n")
    repo.commit("two")
    status = map_status(store, repo.root)
    assert status.usable
    assert status.commits_behind == 2
    assert status.modified_files == ["src/shop/money.py"]


def test_missing_files_are_reported(built: tuple[GitRepo, CoverageMap]) -> None:
    repo, store = built
    repo.remove("src/shop/config.py")
    assert map_status(store, repo.root).missing_files == ["src/shop/config.py"]


def test_map_stays_usable_on_another_history(built: tuple[GitRepo, CoverageMap]) -> None:
    repo, store = built
    repo.git("checkout", "--quiet", "--orphan", "other")
    repo.commit("unrelated history")
    status = map_status(store, repo.root)
    assert status.diverged
    assert status.usable


def test_map_without_its_files_is_not_usable(built: tuple[GitRepo, CoverageMap]) -> None:
    repo, store = built
    store.connection.execute("DELETE FROM manifest")
    store.connection.commit()
    assert not map_status(store, repo.root).usable


def test_empty_map_is_not_usable(tmp_path: Path) -> None:
    with CoverageMap(tmp_path / "map.sqlite") as store:
        status = map_status(store, tmp_path)
    assert not status.exists
    assert not status.usable
