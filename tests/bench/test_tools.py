from impacta_bench.env import RepoEnv, checkout
from impacta_bench.mutation import find_mutants
from impacta_bench.runner import ground_truth, run_suite
from impacta_bench.sampling import sample_commits
from impacta_bench.tools import (
    ToolBuild,
    build_testmon,
    datafile_of_testmon,
    parse_collected,
    select_with_testmon,
)


def test_testmon_records_its_database_outside_the_working_tree(tiny_env: RepoEnv) -> None:
    (commit,) = sample_commits(tiny_env.root, tiny_env.spec, 5)
    checkout(tiny_env.root, commit.parent)
    build = build_testmon(tiny_env)
    assert build.ok, build.error
    assert datafile_of_testmon(tiny_env).is_file()
    assert not tiny_env.root.joinpath(".testmondata").exists()


def test_parse_collected_keeps_node_ids_only() -> None:
    output = (
        "tests/test_a.py::test_f\n"
        "tests/test_a.py::test_g[x-1]\n"
        "\n"
        "Changed test files... 1. ['tests/test_a.py']\n"
        "2/3 tests collected (1 deselected) in 0.01s\n"
    )
    assert parse_collected(output) == ["tests/test_a.py::test_f", "tests/test_a.py::test_g[x-1]"]


def test_testmon_selects_tests_that_ran_the_mutated_function(tiny_env: RepoEnv) -> None:
    (commit,) = sample_commits(tiny_env.root, tiny_env.spec, 5)
    checkout(tiny_env.root, commit.parent)
    build = build_testmon(tiny_env)
    assert build.ok, build.error
    checkout(tiny_env.root, commit.sha)
    baseline = run_suite(tiny_env)
    source = (tiny_env.root / "src/calc/ops.py").read_text(encoding="utf-8")
    (mutant,) = [
        m for m in find_mutants(source, "src/calc/ops.py", {2}) if m.operator == "arithmetic"
    ]
    truth = ground_truth(tiny_env, commit, mutant, baseline.failing)
    assert truth.status == "killed"

    testmon = select_with_testmon(tiny_env, build, truth)
    assert testmon.caught
    assert testmon.selected == ["tests/test_add.py::test_add"]
    assert not testmon.error


def test_a_failed_build_selects_nothing_and_says_why(tiny_env: RepoEnv) -> None:
    (commit,) = sample_commits(tiny_env.root, tiny_env.spec, 5)
    checkout(tiny_env.root, commit.sha)
    source = (tiny_env.root / "src/calc/ops.py").read_text(encoding="utf-8")
    mutant = find_mutants(source, "src/calc/ops.py", {2})[0]
    truth = ground_truth(tiny_env, commit, mutant, set())
    outcome = select_with_testmon(tiny_env, ToolBuild(False, 1.0, "boom\nno data"), truth)
    assert outcome.selected == []
    assert outcome.error == "no data"
