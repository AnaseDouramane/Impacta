from dataclasses import replace
from pathlib import Path

from impacta_bench.env import RepoEnv, checkout
from impacta_bench.mutation import find_mutants
from impacta_bench.runner import ground_truth, run_suite
from impacta_bench.sampling import sample_commits
from impacta_bench.tools import (
    ToolBuild,
    build_testmon,
    datafile_of_testmon,
    parse_collected,
    select_with_picked,
    select_with_testmon,
)


def test_testmon_records_its_database_outside_the_working_tree(tiny_env: RepoEnv) -> None:
    (commit,) = sample_commits(tiny_env.root, tiny_env.spec, 5)
    checkout(tiny_env.root, commit.parent)
    build = build_testmon(tiny_env)
    assert build.ok, build.error
    assert datafile_of_testmon(tiny_env).is_file()
    assert not tiny_env.root.joinpath(".testmondata").exists()


def test_parse_collected_keeps_the_suite_node_ids() -> None:
    known = [
        "tests/test_a.py::test_f",
        "tests/test_a.py::test_g[x-1]",
        "tests/test_u.py::test_echo[cat ]",
        "tests/test_n.py::test_metric[[-9999]--10.0 k]",
    ]
    output = (
        "Changed test files... 1. ['tests/test_a.py']\n"
        + "\n".join(known)
        + "\n\n4/5 tests collected (1 deselected) in 0.01s\n"
    )
    assert parse_collected(output, known) == known
    assert parse_collected(output, known[:1]) == known[:1]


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

    # The commit changed no test file, so picked has nothing to run.
    picked = select_with_picked(tiny_env, commit, truth)
    assert picked.selected == []
    assert not picked.caught
    assert not picked.error


def test_a_failed_build_selects_nothing_and_says_why(tiny_env: RepoEnv) -> None:
    (commit,) = sample_commits(tiny_env.root, tiny_env.spec, 5)
    checkout(tiny_env.root, commit.sha)
    source = (tiny_env.root / "src/calc/ops.py").read_text(encoding="utf-8")
    mutant = find_mutants(source, "src/calc/ops.py", {2})[0]
    truth = ground_truth(tiny_env, commit, mutant, set())
    outcome = select_with_testmon(tiny_env, ToolBuild(False, 1.0, "boom\nno data"), truth)
    assert outcome.selected == []
    assert outcome.error == "no data"


def test_picked_runs_test_files_changed_since_the_parent(tiny_env: RepoEnv) -> None:
    (commit,) = sample_commits(tiny_env.root, tiny_env.spec, 5)
    checkout(tiny_env.root, commit.sha)
    test_file = tiny_env.root / "tests/test_checks.py"
    test_file.write_text(test_file.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    source = (tiny_env.root / "src/calc/ops.py").read_text(encoding="utf-8")
    mutant = find_mutants(source, "src/calc/ops.py", {2})[0]
    truth = ground_truth(tiny_env, commit, mutant, set())
    test_file.write_text(test_file.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    picked = select_with_picked(tiny_env, commit, truth)
    assert picked.selected == [
        "tests/test_checks.py::test_clamp",
        "tests/test_checks.py::test_positive",
    ]
    assert not picked.caught


def test_picked_works_when_warnings_are_errors(tiny_env: RepoEnv) -> None:
    (commit,) = sample_commits(tiny_env.root, tiny_env.spec, 5)
    checkout(tiny_env.root, commit.sha)
    source = (tiny_env.root / "src/calc/ops.py").read_text(encoding="utf-8")
    truth = ground_truth(tiny_env, commit, find_mutants(source, "src/calc/ops.py", {2})[0], set())
    strict = replace(tiny_env, spec=replace(tiny_env.spec, pytest_args=("-W", "error")))
    assert not select_with_picked(strict, commit, truth).error


def test_collection_errors() -> None:
    from impacta_bench.tools import collection_errors

    output = (
        "tests/test_ok.py::test_b\n\n"
        "=========================== short test summary info ============================\n"
        "ERROR tests/test_bad.py\n"
        "ERROR tests/test_worse.py - ModuleNotFoundError: No module named 'x'\n"
        "1 test collected, 2 errors in 0.02s\n"
    )
    assert collection_errors(output) == ["tests/test_bad.py", "tests/test_worse.py"]


def test_a_test_file_that_breaks_counts_as_run_by_the_tool(tiny_env: RepoEnv) -> None:
    (commit,) = sample_commits(tiny_env.root, tiny_env.spec, 5)
    checkout(tiny_env.root, commit.parent)
    build = build_testmon(tiny_env)
    checkout(tiny_env.root, commit.sha)
    baseline = run_suite(tiny_env)

    class Breaking:
        @property
        def id(self) -> str:
            return "breaking"

        @property
        def paths(self) -> tuple[str, ...]:
            return ("src/calc/ops.py",)

        def apply_to(self, root: Path) -> None:
            ops = root / "src" / "calc" / "ops.py"
            source = ops.read_text(encoding="utf-8")
            ops.write_text(source.replace("def clamp(", "def clamped("), encoding="utf-8")

    truth = ground_truth(tiny_env, commit, Breaking(), baseline.failing, baseline=baseline)
    assert truth.killers == {
        "tests/test_checks.py::test_positive",
        "tests/test_checks.py::test_clamp",
    }
    outcome = select_with_testmon(tiny_env, build, truth)
    assert not outcome.error
    assert outcome.caught
