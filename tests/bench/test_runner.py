from dataclasses import replace
from pathlib import Path

from impacta.store import CoverageMap
from impacta_bench.env import RepoEnv, checkout
from impacta_bench.mutation import find_mutants
from impacta_bench.runner import (
    bench_config,
    build_parent_map,
    commit_mutants,
    covers,
    evaluate,
    ground_truth,
    impacta_selection,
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


def test_covers() -> None:
    assert covers("tests/test_a.py", "tests/test_a.py::test_x")
    assert covers("tests/test_a.py::test_x", "tests/test_a.py::test_x")
    assert not covers("tests/test_a.py", "tests/test_ab.py::test_x")
    assert not covers("tests/test_a.py::test_x", "tests/test_a.py::test_xy")
    assert covers("tests/test_a.py::test_x", "tests/test_a.py::test_x[1-2]")


def test_impacta_catches_a_mutant_with_few_tests(tiny_env: RepoEnv) -> None:
    (commit,) = sample_commits(tiny_env.root, tiny_env.spec, 5)
    build_parent_map(tiny_env, commit)
    mutant = next(m for m in commit_mutants(tiny_env, commit, 10, 0) if m.operator == "arithmetic")
    truth = ground_truth(tiny_env, commit, mutant, baseline_failures=set())

    precise = impacta_selection(tiny_env, commit, truth)
    assert precise.caught
    assert precise.selected == ["tests/test_add.py::test_add"]
    assert precise.selected_tests == 1

    static = impacta_selection(tiny_env, commit, truth, use_map=False)
    assert static.caught
    # File level: both test files import calc.ops.
    assert static.selected_tests == 3


def test_evaluate_counts_every_failing_test_left_out() -> None:
    from impacta.coverage import TestResult
    from impacta_bench.runner import GroundTruth, SuiteRun

    suite = SuiteRun(
        {
            "tests/test_a.py::t1": TestResult("failed", 1),
            "tests/test_a.py::t2": TestResult("failed", 1),
            "tests/test_b.py::t3": TestResult("failed", 1),
        },
        3.0,
    )
    truth = GroundTruth("killed", set(suite.results), suite)
    one = evaluate("x", ["tests/test_a.py::t1"], False, truth)
    assert one.caught  # one failing test is enough to be caught
    assert one.killers_missed == 2  # but two failing tests were left out
    assert evaluate("x", ["tests/test_a.py", "tests/test_b.py"], False, truth).killers_missed == 0
    assert evaluate("x", [], True, truth).killers_missed == 0


def test_evaluate_counts_misses() -> None:
    from impacta.coverage import TestResult
    from impacta_bench.runner import GroundTruth, SuiteRun

    suite = SuiteRun(
        {
            "tests/test_a.py::t1": TestResult("failed", 1),
            "tests/test_b.py::t2": TestResult("passed", 1),
        },
        2.0,
    )
    truth = GroundTruth("killed", {"tests/test_a.py::t1"}, suite)
    assert not evaluate("x", ["tests/test_b.py"], False, truth).caught
    assert evaluate("x", ["tests/test_a.py"], False, truth).selected_tests == 1
    everything = evaluate("x", [], True, truth)
    assert everything.caught
    assert everything.selected_tests == 2


def test_impacta_selection_with_a_model(tiny_env: RepoEnv) -> None:
    from impacta.llm.client import StaticClient

    (commit,) = sample_commits(tiny_env.root, tiny_env.spec, 5)
    build_parent_map(tiny_env, commit)
    mutant = next(m for m in commit_mutants(tiny_env, commit, 10, 0) if m.operator == "arithmetic")
    truth = ground_truth(tiny_env, commit, mutant, baseline_failures=set())
    client = StaticClient('{"extra_tests": []}')
    outcome = impacta_selection(tiny_env, commit, truth, llm=client)
    assert outcome.strategy == "impacta+llm"
    assert outcome.caught
    # Only Python changed, so the model was never asked.
    assert client.prompts == []


def test_commit_mutants_add_multi_line_mutants(tiny_env: RepoEnv) -> None:
    (commit,) = sample_commits(tiny_env.root, tiny_env.spec, 5)
    mutants = commit_mutants(tiny_env, commit, count=1, seed=0, multi=2, multi_size=2)
    singles = [m for m in mutants if m.size == 1]
    multis = [m for m in mutants if m.size > 1]
    assert len(singles) == 1
    assert multis
    assert all({p.line for p in m.parts} == {2, 3} for m in multis)
    truth = ground_truth(tiny_env, commit, multis[0], baseline_failures=set())
    assert truth.status == "killed"


def test_run_suite_stops_at_the_repository_timeout(tiny_env: RepoEnv) -> None:
    (tiny_env.root / "tests/test_slow.py").write_text(
        "import time\n\n\ndef test_slow() -> None:\n    time.sleep(30)\n", encoding="utf-8"
    )
    env = replace(tiny_env, spec=replace(tiny_env.spec, timeout=3))
    suite = run_suite(env)
    assert suite.timed_out
    assert suite.seconds < 20


def test_a_same_size_mutant_right_after_a_run_is_not_hidden_by_bytecode(
    tiny_env: RepoEnv,
) -> None:
    # "a + b" becomes "a - b": same size, written within a second of the last import.
    (commit,) = sample_commits(tiny_env.root, tiny_env.spec, 5)
    checkout(tiny_env.root, commit.sha)
    assert not run_suite(tiny_env).failing
    source = (tiny_env.root / "src/calc/ops.py").read_text(encoding="utf-8")
    (mutant,) = [
        m for m in find_mutants(source, "src/calc/ops.py", {2}) if m.operator == "arithmetic"
    ]
    assert len(mutant.replacement) == len(mutant.original)
    truth = ground_truth(tiny_env, commit, mutant, baseline_failures=set())
    assert truth.status == "killed"


def test_first_failure_follows_the_selection_order() -> None:
    from impacta_bench.runner import first_failure

    durations = {"tests/a.py::t1": 1.0, "tests/a.py::t2": 2.0, "tests/b.py::t3": 4.0}
    killers = {"tests/a.py::t2"}
    assert first_failure(["tests/a.py"], durations, killers) == 3.0
    assert first_failure(["tests/a.py::t2", "tests/a.py"], durations, killers) == 2.0
    assert first_failure(["tests/b.py", "tests/a.py::t2"], durations, killers) == 6.0
    assert first_failure(["tests/b.py"], durations, killers) is None


def test_a_test_file_that_no_longer_imports_counts_as_failing(tiny_env: RepoEnv) -> None:
    (commit,) = sample_commits(tiny_env.root, tiny_env.spec, 5)
    baseline = run_suite(tiny_env)
    mutants = commit_mutants(tiny_env, commit, count=10, seed=0)
    arithmetic = next(m for m in mutants if m.operator == "arithmetic")
    # Break the other test file's import as well, as a change removing a name would.
    checks = tiny_env.root / "tests" / "test_checks.py"

    class Breaking:
        @property
        def id(self) -> str:
            return "breaking"

        @property
        def paths(self) -> tuple[str, ...]:
            return (arithmetic.path,)

        def apply_to(self, root: Path) -> None:
            arithmetic.apply_to(root)
            checks.write_text("from calc.ops import missing\n", encoding="utf-8")

    truth = ground_truth(tiny_env, commit, Breaking(), set(), baseline=baseline)
    assert truth.killers == {
        "tests/test_add.py::test_add",
        "tests/test_checks.py::test_positive",
        "tests/test_checks.py::test_clamp",
    }
    # The tests that could not run still count towards the suite's size.
    assert evaluate("x", ["tests/test_add.py"], False, truth).total_tests == 3


def test_tests_an_interrupted_suite_never_reached_are_not_failures(tiny_env: RepoEnv) -> None:
    # A change that makes one test stop the whole session (Ctrl-C, pytest.exit):
    # the tests after it did not run, and nothing says they would fail.
    (commit,) = sample_commits(tiny_env.root, tiny_env.spec, 5)
    baseline = run_suite(tiny_env)
    assert not baseline.unreached
    first = tiny_env.root / "tests" / "test_add.py"

    class Stopping:
        id = "stopping"
        paths = ("tests/test_add.py",)

        def apply_to(self, root: Path) -> None:
            source = first.read_text(encoding="utf-8")
            first.write_text(
                source + "\n\ndef test_stop():\n    raise KeyboardInterrupt\n", encoding="utf-8"
            )

    truth = ground_truth(tiny_env, commit, Stopping(), set(), baseline=baseline)
    assert "tests/test_checks.py::test_clamp" in truth.suite.unreached
    assert not truth.killers
    assert not truth.broken_files()


def test_a_renamed_parameter_id_is_not_a_failure() -> None:
    from impacta.results import TestResult
    from impacta_bench.runner import GroundTruth, SuiteRun, _base

    assert _base("t.py::test_x[12:00]") == "t.py::test_x"
    before = SuiteRun({"t.py::test_x[12:00]": TestResult("passed", 0.1)}, 0.1)
    after = SuiteRun({"t.py::test_x[12:01]": TestResult("passed", 0.1)}, 0.1)
    truth = GroundTruth("survived", set(), after, before)
    assert truth.broken_files() == set()


def test_selecting_any_test_of_a_file_that_no_longer_imports_catches_it() -> None:
    from impacta.results import TestResult
    from impacta_bench.runner import GroundTruth, SuiteRun

    before = SuiteRun(
        {"a.py::t1": TestResult("passed", 1.0), "a.py::t2": TestResult("passed", 1.0)}, 2.0
    )
    after = SuiteRun({}, 0.0)
    truth = GroundTruth("killed", {"a.py::t1"}, after, before)
    assert evaluate("x", ["a.py::t2"], False, truth).caught


def test_a_flaky_failure_is_not_a_killer(tiny_env: RepoEnv) -> None:
    (commit,) = sample_commits(tiny_env.root, tiny_env.spec, 5)
    marker = tiny_env.root.parent / "flaky-ran-once"
    # Fails the first time it runs, then passes: whatever the change.
    flaky_test = (
        "from pathlib import Path\n\n\n"
        "def test_sometimes() -> None:\n"
        f"    marker = Path({str(marker)!r})\n"
        "    first = not marker.exists()\n"
        "    marker.touch()\n"
        "    assert not first\n"
    )

    class AddFlaky:
        @property
        def id(self) -> str:
            return "flaky"

        @property
        def paths(self) -> tuple[str, ...]:
            return ("tests/test_flaky.py",)

        def apply_to(self, root: Path) -> None:
            (root / "tests" / "test_flaky.py").write_text(flaky_test, encoding="utf-8")

    truth = ground_truth(tiny_env, commit, AddFlaky(), set())
    assert truth.flaky == {"tests/test_flaky.py::test_sometimes"}
    assert truth.status == "survived"
    assert (tiny_env.root / "tests" / "test_flaky.py").exists()  # the change stays applied
