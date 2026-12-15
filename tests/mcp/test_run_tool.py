from conftest import call
from helpers import GitRepo, edit_line
from impacta.config import load_config
from impacta.store import CoverageMap


def test_runs_affected_tests_and_reports(repo: GitRepo) -> None:
    edit_line(repo.root / "src/shop/money.py", 6, '    return f"EUR {cents / 100:.2f}"')
    report = call(repo, "run_impacted_tests")
    assert report["summary"] == "Ran 2 test(s) (2 selected): 2 failed."
    assert [f["nodeid"] for f in report["failures"]] == [
        "tests/test_checkout.py::test_receipt",
        "tests/test_money.py::test_format_price",
    ]
    message = report["failures"][1]["message"]
    assert message.splitlines()[0] == '>       assert format_price(1250) == "€12.50"'
    assert "E       AssertionError: assert 'EUR 12.50' == '€12.50'" in message
    assert message.splitlines()[-1].startswith("tests/test_money.py:9: AssertionError")
    assert len(message.splitlines()) <= 20
    assert report["exit_code"] == 1
    with CoverageMap.open(load_config(repo.root)) as store:
        # The map moved past the change; the failing tests stay owed a run.
        assert store.pending() == {
            "tests/test_checkout.py::test_receipt": "failed in the last run",
            "tests/test_money.py::test_format_price": "failed in the last run",
        }
    again = call(repo, "run_impacted_tests")
    assert again["summary"] == "Ran 2 test(s) (2 selected): 2 failed."


def test_nothing_to_run(repo: GitRepo) -> None:
    assert call(repo, "run_impacted_tests") == {
        "summary": "No tests affected by changes since the last recorded run.",
        "ran": 0,
    }


def test_passing_run(repo: GitRepo) -> None:
    edit_line(
        repo.root / "src/shop/discounts.py", 9, "    return max(0, cents - to_cents(amount) + 0)"
    )
    report = call(repo, "run_impacted_tests")
    assert report["summary"] == "Ran 1 test(s) (1 selected): all passed."
    assert report["passed"] == 1


def test_timeout_is_reported(repo: GitRepo) -> None:
    repo.write(
        "tests/test_slow.py", "import time\n\n\ndef test_slow() -> None:\n    time.sleep(30)\n"
    )
    report = call(repo, "run_impacted_tests", {"timeout_seconds": 1})
    assert report["summary"] == "Could not run the tests."
    assert "timed out after 1s" in report["error"]
