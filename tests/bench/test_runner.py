from impacta.store import CoverageMap
from impacta_bench.env import RepoEnv
from impacta_bench.runner import (
    bench_config,
    build_parent_map,
    commit_mutants,
    ground_truth,
    run_suite,
)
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


def test_run_suite_reports_each_test(tiny_env: RepoEnv) -> None:
    suite = run_suite(tiny_env)
    assert not suite.timed_out
    assert sorted(suite.results) == [
        "tests/test_add.py::test_add",
        "tests/test_checks.py::test_clamp",
        "tests/test_checks.py::test_positive",
    ]
    assert suite.failing == set()


def test_commit_mutants_target_changed_lines(tiny_env: RepoEnv) -> None:
    (commit,) = sample_commits(tiny_env.root, tiny_env.spec, 5)
    mutants = commit_mutants(tiny_env, commit, count=10, seed=0)
    # The commit only touched the body of add(): lines 2 and 3.
    assert mutants
    assert {m.line for m in mutants} <= {2, 3}
    assert all(m.path == "src/calc/ops.py" for m in mutants)


def test_ground_truth_finds_the_killing_tests(tiny_env: RepoEnv) -> None:
    (commit,) = sample_commits(tiny_env.root, tiny_env.spec, 5)
    mutants = commit_mutants(tiny_env, commit, count=10, seed=0)
    arithmetic = next(m for m in mutants if m.operator == "arithmetic")
    truth = ground_truth(tiny_env, commit, arithmetic, baseline_failures=set())
    assert truth.status == "killed"
    assert truth.killers == {"tests/test_add.py::test_add"}


def test_baseline_failures_are_not_killers(tiny_env: RepoEnv) -> None:
    (commit,) = sample_commits(tiny_env.root, tiny_env.spec, 5)
    arithmetic = next(
        m for m in commit_mutants(tiny_env, commit, 10, 0) if m.operator == "arithmetic"
    )
    truth = ground_truth(
        tiny_env, commit, arithmetic, baseline_failures={"tests/test_add.py::test_add"}
    )
    assert truth.status == "survived"
