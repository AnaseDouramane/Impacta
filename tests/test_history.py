from pathlib import Path

from helpers import GitRepo, edit_line, sample_repo_with_map
from impacta.config import load_config
from impacta.coverage import TestResult
from impacta.engine import select
from impacta.git import code_state
from impacta.store import HISTORY_RUNS, CoverageMap


def _results(**outcomes: str) -> dict[str, TestResult]:
    return {
        f"tests/test_x.py::{name}": TestResult(outcome, 0.1) for name, outcome in outcomes.items()
    }


def test_flaky_means_both_outcomes_on_the_same_code(tmp_path: Path) -> None:
    with CoverageMap(tmp_path / "map.sqlite") as store:
        store.record_run("state-a", _results(test_one="passed", test_two="passed"))
        store.record_run("state-a", _results(test_one="failed", test_two="passed"))
        # A failure on different code is a real failure, not flakiness.
        store.record_run("state-b", _results(test_one="passed", test_two="failed"))
        assert store.flaky_tests() == {"tests/test_x.py::test_one"}


def test_skips_do_not_count_as_flaky(tmp_path: Path) -> None:
    with CoverageMap(tmp_path / "map.sqlite") as store:
        store.record_run("s", _results(test_one="passed"))
        store.record_run("s", _results(test_one="skipped"))
        assert store.flaky_tests() == set()


def test_history_is_bounded(tmp_path: Path) -> None:
    with CoverageMap(tmp_path / "map.sqlite") as store:
        for index in range(HISTORY_RUNS + 5):
            store.record_run(f"state-{index}", _results(test_one="passed"))
        runs = store.connection.execute("SELECT COUNT(*) FROM run").fetchone()[0]
        results = store.connection.execute("SELECT COUNT(*) FROM result").fetchone()[0]
    assert runs == HISTORY_RUNS
    assert results == HISTORY_RUNS


def test_code_state_tracks_local_changes(git_repo: GitRepo) -> None:
    git_repo.write("a.py", "A = 1\n")
    git_repo.commit()
    clean = code_state(git_repo.root)
    assert clean == code_state(git_repo.root)
    git_repo.write("a.py", "A = 2\n")
    edited = code_state(git_repo.root)
    assert edited != clean
    git_repo.write("b.py", "B = 1\n")
    assert code_state(git_repo.root) != edited


def test_code_state_outside_git(tmp_path: Path) -> None:
    assert code_state(tmp_path) == ""


def test_selection_flags_flaky_tests(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    state = code_state(repo.root)
    with CoverageMap.open(load_config(repo.root)) as store:
        nodeid = "tests/test_discounts.py::test_apply_fixed_never_negative"
        store.record_run(state, {nodeid: TestResult("passed", 0.1)})
        store.record_run(state, {nodeid: TestResult("failed", 0.1)})
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return 0")
    selection = select(load_config(repo.root))
    assert selection.flaky_tests == [nodeid]
