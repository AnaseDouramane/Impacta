from conftest import call
from helpers import GitRepo, edit_line
from impacta.config import load_config
from impacta.store import CoverageMap


def test_runs_affected_tests_and_reports(repo: GitRepo) -> None:
    edit_line(repo.root / "src/shop/money.py", 6, '    return f"EUR {cents / 100:.2f}"')
    report = call(repo, "run_impacted_tests")
    assert report["summary"] == "Ran 2 test(s) (2 selected): 2 failed."
    assert report["failures"] == [
        "tests/test_checkout.py::test_receipt",
        "tests/test_money.py::test_format_price",
    ]
    assert report["exit_code"] == 1
    with CoverageMap.open(load_config(repo.root)) as store:
        assert store.stale_files() == {"src/shop/money.py"}


def test_nothing_to_run(repo: GitRepo) -> None:
    assert call(repo, "run_impacted_tests") == {
        "summary": "No tests affected by changes since HEAD.",
        "ran": 0,
    }


def test_passing_run(repo: GitRepo) -> None:
    edit_line(
        repo.root / "src/shop/discounts.py", 9, "    return max(0, cents - to_cents(amount) + 0)"
    )
    report = call(repo, "run_impacted_tests")
    assert report["summary"] == "Ran 1 test(s) (1 selected): all passed."
    assert report["passed"] == 1
