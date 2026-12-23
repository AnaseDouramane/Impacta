from helpers import GitRepo, edit_line, sample_repo_with_map
from impacta.config import load_config
from impacta.engine import select
from impacta.ordering import FAILED, PASSED, UNKNOWN, LastRun, order_tests
from impacta.results import TestResult
from impacta.select import SelectedTest

RESULTS = {
    "tests/test_a.py::test_slow": TestResult("passed", 2.0),
    "tests/test_a.py::test_fast": TestResult("passed", 0.1),
    "tests/test_b.py::test_broken": TestResult("failed", 5.0),
    "tests/test_c.py::test_ok": TestResult("passed", 0.5),
}


def _tests(*nodeids: str) -> list[SelectedTest]:
    return [SelectedTest(nodeid, ("reason",)) for nodeid in nodeids]


def test_summarize_single_tests_and_files() -> None:
    last = LastRun(RESULTS)
    assert last.summarize("tests/test_a.py::test_fast") == (PASSED, 0.1)
    assert last.summarize("tests/test_a.py") == (PASSED, 2.1)
    assert last.summarize("tests/test_b.py") == (FAILED, 5.0)
    assert last.summarize("tests/test_new.py") == (UNKNOWN, 0.0)


def test_failures_first_then_new_then_fastest() -> None:
    ordered = order_tests(
        _tests(
            "tests/test_a.py::test_slow",
            "tests/test_c.py",
            "tests/test_new.py",
            "tests/test_a.py::test_fast",
            "tests/test_b.py::test_broken",
        ),
        RESULTS,
    )
    assert [test.path for test in ordered] == [
        "tests/test_b.py::test_broken",
        "tests/test_new.py",
        "tests/test_a.py::test_fast",
        "tests/test_c.py",
        "tests/test_a.py::test_slow",
    ]


def test_engine_puts_last_failures_first(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    # Re-record the map with a failing test.
    test_file = repo.root / "tests/test_money.py"
    original = test_file.read_text()
    test_file.write_text(original.replace("== 2000", "== 1"))
    from helpers import build_map

    build_map(repo)
    test_file.write_text(original)
    edit_line(repo.root / "src/shop/money.py", 2, "    return int(round(amount * 100))")
    selection = select(load_config(repo.root))
    assert selection.nodeids[0] == "tests/test_money.py::test_to_cents_rounds"
