import shutil
from pathlib import Path
from typing import Any

import pytest

from helpers import GitRepo
from impacta.config import load_config
from impacta.git import ChangedFile, working_tree_changes
from impacta.select import select_tests


def _expected_tests(expected_graph: dict[str, Any], module: str) -> list[str]:
    """Tests that reach ``module`` or, for a package, anything inside it."""
    return sorted(
        test
        for test, reached in expected_graph["tests"].items()
        if any(name == module or name.startswith(f"{module}.") for name in reached)
    )


@pytest.mark.parametrize(
    "module",
    [
        "shop",
        "shop.money",
        "shop.utils",
        "shop.utils.strings",
        "shop.catalog",
        "shop.discounts",
        "shop.cart",
        "shop.config",
        "shop.checkout",
    ],
)
def test_selection_matches_expected_graph(
    sample_project: Path, expected_graph: dict[str, Any], module: str
) -> None:
    path = expected_graph_path(sample_project, module)
    selection = select_tests(load_config(sample_project), [ChangedFile(path, "modified")])
    assert selection.paths == _expected_tests(expected_graph, module)
    assert selection.changed_modules == {module}


def expected_graph_path(project: Path, module: str) -> str:
    base = Path("src", *module.split("."))
    package_init = base / "__init__.py"
    return (
        package_init if (project / package_init).exists() else base.with_suffix(".py")
    ).as_posix()


def test_reasons_name_the_changed_module(sample_project: Path) -> None:
    selection = select_tests(
        load_config(sample_project), [ChangedFile("src/shop/discounts.py", "modified")]
    )
    by_path = {test.path: test.reasons for test in selection.tests}
    assert by_path["tests/test_cart.py"] == ("depends on shop.discounts",)


def test_changed_test_file_is_selected(sample_project: Path) -> None:
    selection = select_tests(
        load_config(sample_project), [ChangedFile("tests/test_money.py", "modified")]
    )
    assert selection.paths == ["tests/test_money.py"]
    assert selection.tests[0].reasons == ("test file changed",)


def test_non_python_files_are_reported_as_unmapped(sample_project: Path) -> None:
    selection = select_tests(
        load_config(sample_project),
        [
            ChangedFile("src/shop/data/tax_rates.json", "modified"),
            ChangedFile("README.md", "modified"),
        ],
    )
    assert selection.paths == []
    assert selection.unmapped_files == ["src/shop/data/tax_rates.json", "README.md"]


def test_deleted_module_requires_full_suite(sample_project: Path) -> None:
    (sample_project / "src/shop/config.py").unlink()
    selection = select_tests(
        load_config(sample_project), [ChangedFile("src/shop/config.py", "deleted")]
    )
    assert selection.needs_full_suite
    assert "shop.config" in selection.full_suite_reasons[0]


def test_end_to_end_with_git(git_repo: GitRepo, sample_project: Path) -> None:
    shutil.copytree(sample_project, git_repo.root, dirs_exist_ok=True)
    git_repo.commit("import sample project")
    money = git_repo.root / "src/shop/money.py"
    money.write_text(money.read_text() + "\n\nZERO = 0\n")
    config = load_config(git_repo.root)
    selection = select_tests(config, working_tree_changes(git_repo.root))
    assert selection.paths == [
        "tests/test_cart.py",
        "tests/test_catalog.py",
        "tests/test_checkout.py",
        "tests/test_discounts.py",
        "tests/test_money.py",
    ]
