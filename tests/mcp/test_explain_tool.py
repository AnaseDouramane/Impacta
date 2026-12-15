from conftest import call
from helpers import GitRepo, edit_line


def test_selected_test(repo: GitRepo) -> None:
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return 0")
    result = call(
        repo,
        "explain_selection",
        {"nodeid": "tests/test_discounts.py::test_apply_fixed_never_negative"},
    )
    assert result["selected"] is True
    assert result["reasons"] == ["runs src/shop/discounts.py:9"]


def test_file_level_question(repo: GitRepo) -> None:
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return 0")
    result = call(repo, "explain_selection", {"nodeid": "tests/test_discounts.py"})
    assert result["selected"] is True
    assert result["reasons"] == [
        "tests/test_discounts.py::test_apply_fixed_never_negative: runs src/shop/discounts.py:9"
    ]


def test_not_selected_test(repo: GitRepo) -> None:
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return 0")
    result = call(repo, "explain_selection", {"nodeid": "tests/test_strings.py::test_slugify"})
    assert result["selected"] is False
    assert "runs no changed line and imports no changed module" in result["why_not"]


def test_nothing_changed(repo: GitRepo) -> None:
    result = call(repo, "explain_selection", {"nodeid": "tests/test_money.py"})
    assert result["why_not"] == "nothing changed since the last recorded run"
