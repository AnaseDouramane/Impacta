from impacta.store import CoverageMap
from impacta_bench.env import RepoEnv
from impacta_bench.runner import bench_config, build_parent_map
from impacta_bench.sampling import sample_commits


def test_build_parent_map(tiny_env: RepoEnv) -> None:
    (commit,) = sample_commits(tiny_env.root, tiny_env.spec, 5)
    build = build_parent_map(tiny_env, commit)
    assert build.tests == 3
    assert build.failing == set()
    config = bench_config(tiny_env)
    assert not config.store_path.resolve().is_relative_to(tiny_env.root.resolve())
    with CoverageMap.open(config) as store:
        assert store.commit == commit.parent
    # The work tree stays clean, so the map does not show up as a change.
    from impacta_bench.env import git

    assert git(tiny_env.root, "status", "--porcelain") == ""
