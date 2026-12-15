from conftest import call
from helpers import GitRepo, edit_line


def test_select_tests_reports_affected_tests(repo: GitRepo) -> None:
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return 0")
    report = call(repo, "select_tests")
    assert (
        report["summary"] == "1 test(s) affected by 1 changed file(s) since the last recorded run."
    )
    assert report["tests"] == [
        {
            "nodeid": "tests/test_discounts.py::test_apply_fixed_never_negative",
            "reasons": ["runs src/shop/discounts.py:9"],
        }
    ]
    assert report["full_suite"] is False


def test_select_tests_with_nothing_changed(repo: GitRepo) -> None:
    report = call(repo, "select_tests", {"base": "HEAD"})
    assert report["summary"] == "No tests affected by changes since HEAD."
    assert report["tests"] == []
    report = call(repo, "select_tests")
    assert report["summary"] == "No tests affected by changes since the last recorded run."


def test_select_tests_full_suite_and_untraced(repo: GitRepo) -> None:
    repo.write("requirements.txt", "requests\n")
    repo.write("src/shop/data/currencies.yaml", "EUR: 1\n")
    report = call(repo, "select_tests")
    assert report["full_suite"] is True
    assert report["summary"].startswith("Run the full suite: requirements.txt changed")
    assert "Not traced: src/shop/data/currencies.yaml." in report["summary"]


def test_select_tests_budget(repo: GitRepo) -> None:
    edit_line(repo.root / "src/shop/money.py", 2, "    return int(amount * 100)")
    assert call(repo, "select_tests", {"budget_seconds": 0})["tests"] == []
