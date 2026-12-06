import shutil
from pathlib import Path

import pytest

from helpers import GitRepo, edit_line, sample_repo_with_map
from impacta.ci import run_ci
from impacta.config import load_config
from impacta.coverage import TestResult
from impacta.engine import select
from impacta.sharding import shard

RESULTS = {f"t.py::t{n}": TestResult("passed", float(n)) for n in range(1, 9)}
NODEIDS = list(RESULTS)


def test_shards_cover_everything_once() -> None:
    parts = [shard(NODEIDS, RESULTS, index, 3) for index in (1, 2, 3)]
    flat = [nodeid for part in parts for nodeid in part]
    assert sorted(flat) == sorted(NODEIDS)
    assert len(flat) == len(set(flat))


def test_shards_are_balanced_by_duration() -> None:
    loads = [sum(RESULTS[n].duration for n in shard(NODEIDS, RESULTS, i, 2)) for i in (1, 2)]
    assert loads == [18.0, 18.0]


def test_unknown_tests_count_as_median() -> None:
    parts = [shard(["new.py", *NODEIDS], RESULTS, i, 2) for i in (1, 2)]
    assert sum("new.py" in part for part in parts) == 1


def test_single_shard_keeps_order() -> None:
    assert shard(NODEIDS, RESULTS, 1, 1) == NODEIDS


@pytest.mark.parametrize(("index", "total"), [(0, 2), (3, 2), (1, 0)])
def test_invalid_shards(index: int, total: int) -> None:
    with pytest.raises(ValueError, match="does not exist"):
        shard(NODEIDS, RESULTS, index, total)


def test_sharded_ci_runs_cover_the_selection(git_repo: GitRepo, tmp_path: Path) -> None:
    repo = sample_repo_with_map(git_repo)
    edit_line(repo.root / "src/shop/money.py", 2, "    return int(round(amount * 100))")
    config = load_config(repo.root)
    expected = len(select(config, base="HEAD").tests)
    # Parallel jobs each start from the same cached map.
    cached = tmp_path / "cached-map"
    shutil.copytree(config.store_path, cached)
    ran: list[int] = []
    for index in (1, 2):
        shutil.rmtree(config.store_path)
        shutil.copytree(cached, config.store_path)
        result = run_ci(config, "HEAD", mode="selected", env={}, shard_index=index, shards=2)
        assert not result.map_rebuilt
        ran.append(result.report.ran if result.report else 0)
    assert sum(ran) == expected  # every selected test, split across the two jobs
    assert all(ran)


def test_sharded_full_runs_do_not_refresh_the_map(git_repo: GitRepo, tmp_path: Path) -> None:
    repo = sample_repo_with_map(git_repo)
    config = load_config(repo.root)
    # Parallel jobs each start from the same cached map, so they agree on the split.
    cached = tmp_path / "cached-map"
    shutil.copytree(config.store_path, cached)
    totals = []
    for index in (1, 2):
        shutil.rmtree(config.store_path)
        shutil.copytree(cached, config.store_path)
        result = run_ci(config, "HEAD", mode="full", env={}, shard_index=index, shards=2)
        assert result.mode == "full"
        assert not result.map_rebuilt
        totals.append(result.report.ran if result.report else 0)
    assert sum(totals) == 11
