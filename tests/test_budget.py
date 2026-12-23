from helpers import GitRepo, edit_line, sample_repo_with_map
from impacta.budget import ALWAYS_RUN, apply_budget, risk
from impacta.config import load_config
from impacta.engine import select
from impacta.ordering import LastRun
from impacta.results import TestResult
from impacta.select import SelectedTest

RESULTS = {
    "tests/test_a.py::test_line_hit": TestResult("passed", 1.0),
    "tests/test_a.py::test_failed_before": TestResult("failed", 3.0),
    "tests/test_b.py::test_import_only": TestResult("passed", 2.0),
    "tests/test_c.py::test_flaky": TestResult("passed", 0.5),
    "tests/test_d.py::test_pinned": TestResult("passed", 9.0),
}

TESTS = [
    SelectedTest("tests/test_a.py::test_line_hit", ("runs src/a.py:3",)),
    SelectedTest("tests/test_a.py::test_failed_before", ("runs src/a.py:3",)),
    SelectedTest("tests/test_b.py::test_import_only", ("depends on a",)),
    SelectedTest("tests/test_c.py::test_flaky", ("runs src/a.py:4",)),
    SelectedTest("tests/test_new.py", ("test file changed",)),
    SelectedTest("tests/test_d.py::test_pinned", (ALWAYS_RUN,)),
]


def test_risk_ranking() -> None:
    flaky = {"tests/test_c.py::test_flaky"}
    scores = {test.path: risk(test, LastRun(RESULTS), flaky) for test in TESTS}
    assert scores["tests/test_a.py::test_failed_before"] > scores["tests/test_new.py"]
    assert scores["tests/test_new.py"] > scores["tests/test_a.py::test_line_hit"]
    assert scores["tests/test_a.py::test_line_hit"] > scores["tests/test_b.py::test_import_only"]
    assert scores["tests/test_b.py::test_import_only"] > scores["tests/test_c.py::test_flaky"]


def test_budget_keeps_riskiest_tests_that_fit() -> None:
    fitted = apply_budget(TESTS, RESULTS, budget_seconds=6.0, flaky={"tests/test_c.py::test_flaky"})
    kept = [test.path for test in fitted.kept]
    # The pinned test is always kept and reserved first, even though it alone exceeds
    # the budget, so nothing else fits.
    assert kept == ["tests/test_d.py::test_pinned"]
    assert {test.path for test in fitted.dropped} | set(kept) == {test.path for test in TESTS}


def test_budget_without_pinned_tests() -> None:
    tests = [t for t in TESTS if ALWAYS_RUN not in t.reasons]
    fitted = apply_budget(tests, RESULTS, budget_seconds=4.0)
    kept = [test.path for test in fitted.kept]
    # By risk: the previous failure (3s) fits; the new test (median 2s) does not; of the two
    # line hits the faster one (0.5s) fits and the other (1s) does not.
    assert kept == ["tests/test_a.py::test_failed_before", "tests/test_c.py::test_flaky"]
    assert fitted.estimated_seconds == 3.5


def test_kept_tests_keep_their_original_order() -> None:
    tests = [t for t in TESTS if ALWAYS_RUN not in t.reasons]
    fitted = apply_budget(tests, RESULTS, budget_seconds=100)
    assert fitted.kept == tests
    assert fitted.dropped == []


def test_engine_budget(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    edit_line(repo.root / "src/shop/money.py", 2, "    return int(amount * 100)")
    full = select(load_config(repo.root))
    tight = select(load_config(repo.root), budget_seconds=0.0)
    assert len(full.tests) > 1
    assert tight.tests == []
    assert len(tight.dropped_by_budget) == len(full.tests)
