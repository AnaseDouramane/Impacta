import pytest

from helpers import GitRepo, sample_repo_with_map
from impacta.config import load_config
from impacta.engine import select
from impacta.noncode import classify, runtime_changes


@pytest.mark.parametrize(
    ("path", "kind"),
    [
        ("README.md", "docs"),
        ("docs/guide.txt", "docs"),
        ("LICENSE", "docs"),
        (".github/workflows/ci.yml", "ci"),
        (".pre-commit-config.yaml", "ci"),
        ("app/migrations/0002_add_field.py", "migration"),
        ("alembic/versions/abc.py", "migration"),
        ("scripts/release.py", "script"),
        ("tests/fixtures/users.json", "fixture"),
        ("tests/roots/test-footnotes/index.rst", "fixture"),
        ("tests/README.md", "fixture"),
        ("db/schema.sql", "sql"),
        ("src/app/templates/email.txt", "template"),
        ("src/app/page.html", "template"),
        ("src/shop/data/tax_rates.json", "data"),
        ("src/humanize/locale/fr/LC_MESSAGES/humanize.po", "data"),
        ("config/settings.yaml", "data"),
        ("assets/logo.png", "other"),
    ],
)
def test_classify(path: str, kind: str) -> None:
    assert classify(path) == kind


def test_runtime_changes_drop_docs_and_ci() -> None:
    changes = runtime_changes(["README.md", ".github/x.yml", "data/a.json", "q.sql"])
    assert changes == {"data/a.json": "data", "q.sql": "sql"}


def test_engine_reports_non_code_changes(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    (repo.root / "src/shop/data/tax_rates.json").write_text('{"IT": 22}\n')
    repo.write("README.md", "changed\n")
    selection = select(load_config(repo.root))
    assert selection.non_code_changes == {"src/shop/data/tax_rates.json": "data"}
