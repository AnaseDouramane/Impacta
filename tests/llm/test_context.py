from helpers import GitRepo, sample_repo_with_map
from impacta.config import load_config
from impacta.llm.context import build_context, change_excerpt, list_test_functions, name_hints


def test_inventory_lists_test_functions(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    repo.write(
        "tests/test_classes.py",
        "class TestThing:\n    def test_a(self) -> None:\n        pass\n\n"
        "    def helper(self) -> None:\n        pass\n",
    )
    inventory = list_test_functions(repo.root, load_config(repo.root))
    assert inventory["tests/test_money.py"] == ["test_to_cents_rounds", "test_format_price"]
    assert inventory["tests/test_classes.py"] == ["TestThing::test_a"]


def test_change_excerpt_shows_diff_or_new_content(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    (repo.root / "src/shop/data/tax_rates.json").write_text('{"IT": 23}\n')
    assert '+{"IT": 23}' in change_excerpt(repo.root, "src/shop/data/tax_rates.json", "HEAD")
    repo.write("src/shop/data/new.yaml", "a: 1\n")
    assert change_excerpt(repo.root, "src/shop/data/new.yaml", "HEAD") == "+a: 1"


def test_name_hints(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    assert name_hints(repo.root, load_config(repo.root), "data/discounts.yaml") == [
        "src/shop/cart.py",
        "tests/test_discounts.py",
    ]
    assert name_hints(repo.root, load_config(repo.root), "a.yml") == []


def test_build_context(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    repo.write("src/shop/data/currencies.yaml", "EUR: 1\n")
    context = build_context(
        load_config(repo.root),
        {"src/shop/data/currencies.yaml": "data"},
        ["tests/test_money.py"],
    )
    assert "### src/shop/data/currencies.yaml (data)" in context.text
    assert "+EUR: 1" in context.text
    assert "## Already selected (do not repeat)\ntests/test_money.py" in context.text
    assert "tests/test_cart.py: test_subtotal, test_total_with_discount" in context.text
    assert "tests/test_cart.py::test_subtotal" in context.test_ids
    assert "tests/test_cart.py" in context.test_files


def test_context_respects_the_budget(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    repo.write("x.yaml", "a: 1\n")
    context = build_context(load_config(repo.root), {"x.yaml": "data"}, [], max_chars=200)
    assert len(context.text) < 320
    assert "more test files" in context.text
