from impacta_bench.env import RepoEnv, checkout
from impacta_bench.sampling import sample_commits
from impacta_bench.tools import build_testmon, datafile_of_testmon


def test_testmon_records_its_database_outside_the_working_tree(tiny_env: RepoEnv) -> None:
    (commit,) = sample_commits(tiny_env.root, tiny_env.spec, 5)
    checkout(tiny_env.root, commit.parent)
    build = build_testmon(tiny_env)
    assert build.ok, build.error
    assert datafile_of_testmon(tiny_env).is_file()
    assert not tiny_env.root.joinpath(".testmondata").exists()
