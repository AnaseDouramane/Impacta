"""Replay one repository's commits."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from impacta.config import Config
from impacta.coverage import run_with_coverage
from impacta.store import MAP_FILENAME, CoverageMap, read_coverage_data
from impacta_bench.env import RepoEnv, checkout
from impacta_bench.sampling import SampledCommit


@dataclass
class MapBuild:
    """The coverage map recorded at a commit's parent."""

    tests: int
    files: int
    seconds: float
    failing: set[str] = field(default_factory=set)


def bench_config(env: RepoEnv) -> Config:
    """Impacta settings for a benchmark repository; the map lives outside the work tree."""
    return Config(
        root=env.root,
        source_paths=env.spec.source_paths,
        test_paths=env.spec.test_paths,
        store_dir=env.store_dir,
    )


def build_parent_map(env: RepoEnv, commit: SampledCommit) -> MapBuild:
    """Check out the commit's parent and record the coverage map there."""
    checkout(env.root, commit.parent)
    config = bench_config(env)
    for leftover in config.store_path.glob(f"{MAP_FILENAME}*"):
        leftover.unlink()
    started = time.perf_counter()
    run = run_with_coverage(
        config,
        list(env.spec.test_paths),
        python=str(env.python),
        pytest_args=env.spec.pytest_args,
    )
    with CoverageMap.open(config) as store:
        stats = store.replace_all(
            read_coverage_data(run.data_file, env.root), env.root, run.results
        )
        store.stamp(env.root)
    return MapBuild(
        tests=stats.tests,
        files=stats.files,
        seconds=time.perf_counter() - started,
        failing={nodeid for nodeid, r in run.results.items() if r.outcome == "failed"},
    )
