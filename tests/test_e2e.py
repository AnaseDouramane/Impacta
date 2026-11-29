"""A realistic sequence of commits on the sample project, end to end."""

import json
import re
import subprocess
import sys

from typer.testing import CliRunner

from helpers import GitRepo, copy_sample_project, edit_line
from impacta.cli import app

runner = CliRunner()


def _impacta(repo: GitRepo, *args: str) -> str:
    result = runner.invoke(app, [*args, "--project", str(repo.root)])
    assert result.exit_code in (0, 1), result.output
    return result.output


def _select(repo: GitRepo, base: str = "HEAD") -> dict[str, object]:
    data: dict[str, object] = json.loads(_impacta(repo, "select", "--base", base, "--json"))
    return data


def _failing(repo: GitRepo, *args: str) -> set[str]:
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rf", *args],
        cwd=repo.root,
        capture_output=True,
        text=True,
        check=False,
    )
    return set(re.findall(r"^FAILED (\S+)", result.stdout, flags=re.MULTILINE))


def test_commit_sequence(git_repo: GitRepo) -> None:
    repo = git_repo
    copy_sample_project(repo.root / "_sample")
    for item in (repo.root / "_sample").iterdir():
        item.rename(repo.root / item.name)
    (repo.root / "_sample").rmdir()
    repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    repo.commit("sample project")

    assert "11 tests" in _impacta(repo, "map", "build")

    # 1. A change inside a function body selects single tests.
    edit_line(repo.root / "src/shop/money.py", 6, '    return f"€{cents / 100:,.2f}"')
    repo.commit("thousands separator")
    selection = _select(repo, "HEAD~1")
    nodeids = sorted(t["nodeid"] for t in selection["tests"])  # type: ignore[attr-defined]
    assert nodeids == [
        "tests/test_checkout.py::test_receipt",
        "tests/test_money.py::test_format_price",
    ]
    assert "2 passed" in _impacta(repo, "run", "--base", "HEAD~1")

    # 2. A new module with its own test is found through the import graph.
    repo.write("src/shop/shipping.py", "def cost(weight: float) -> int:\n    return 500\n")
    repo.write(
        "tests/test_shipping.py",
        "from shop.shipping import cost\n\n\ndef test_cost() -> None:\n    assert cost(1) == 500\n",
    )
    repo.commit("shipping")
    selection = _select(repo, "HEAD~1")
    assert [t["nodeid"] for t in selection["tests"]] == ["tests/test_shipping.py"]  # type: ignore[index]

    # 3. Data files are reported as untraced rather than silently ignored.
    (repo.root / "src/shop/data/tax_rates.json").write_text(
        '{"IT": 22, "FR": 20, "DE": 19, "ES": 21}\n'
    )
    selection = _select(repo)
    assert selection["unmapped_files"] == ["src/shop/data/tax_rates.json"]
    repo.git("checkout", "--", "src/shop/data/tax_rates.json")

    # 4. A bug is caught by the selected tests, and by nothing the selection skipped.
    edit_line(
        repo.root / "src/shop/discounts.py", 5, "    return cents - round(cents * percent / 1000)"
    )
    selected_failures = _failing(repo, "--impacta")
    full_failures = _failing(repo)
    assert (
        selected_failures
        == full_failures
        == {
            "tests/test_cart.py::test_total_with_discount",
            "tests/test_discounts.py::test_apply_percentage",
        }
    )
    repo.git("checkout", "--", "src/shop/discounts.py")

    # 5. A conftest change selects every test below it.
    repo.write("tests/conftest.py", "import pytest\n")
    selection = _select(repo)
    assert len(selection["tests"]) == 7  # type: ignore[arg-type]
