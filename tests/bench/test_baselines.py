from impacta.coverage import TestResult
from impacta_bench.baselines import filename_match, random_same_size, run_all
from impacta_bench.env import RepoEnv
from impacta_bench.runner import GroundTruth, SuiteRun, commit_mutants, ground_truth
from impacta_bench.sampling import sample_commits

SUITE = SuiteRun({f"tests/test_m.py::t{n}": TestResult("passed", 0.1) for n in range(20)}, 2.0)
TRUTH = GroundTruth("killed", {"tests/test_m.py::t3"}, SUITE)


def test_run_all_is_always_safe() -> None:
    outcome = run_all(TRUTH)
    assert outcome.caught
    assert outcome.selected_tests == 20


def test_random_is_reproducible_and_sized() -> None:
    first = random_same_size(5, TRUTH, "mutant-1")
    assert first.selected_tests == 5
    assert first.selected == random_same_size(5, TRUTH, "mutant-1").selected
    assert random_same_size(50, TRUTH, "x").selected_tests == 20


def test_filename_match(tiny_env: RepoEnv) -> None:
    (commit,) = sample_commits(tiny_env.root, tiny_env.spec, 5)
    mutant = next(m for m in commit_mutants(tiny_env, commit, 10, 0) if m.operator == "arithmetic")
    truth = ground_truth(tiny_env, commit, mutant, set())
    # The changed module is ops.py; no test file is called test_ops.py, so the heuristic misses.
    outcome = filename_match(tiny_env, commit, truth)
    assert outcome.selected == []
    assert not outcome.caught
