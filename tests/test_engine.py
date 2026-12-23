import pytest

from helpers import GitRepo, build_map, copy_sample_project, edit_line, sample_repo_with_map
from impacta.config import load_config
from impacta.engine import select
from impacta.store import CoverageMap


@pytest.fixture
def repo(git_repo: GitRepo) -> GitRepo:
    return sample_repo_with_map(git_repo)


def test_without_map_selection_is_static(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return max(1, cents - to_cents(amount))")
    selection = select(load_config(repo.root), use_map=False)
    assert selection.strategy == "static"
    assert sorted(selection.nodeids) == [
        "tests/test_cart.py",
        "tests/test_checkout.py",
        "tests/test_discounts.py",
    ]


def test_body_change_selects_single_tests(repo: GitRepo) -> None:
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return max(1, cents - to_cents(amount))")
    selection = select(load_config(repo.root))
    assert selection.strategy == "coverage+static"
    assert sorted(selection.nodeids) == ["tests/test_discounts.py::test_apply_fixed_never_negative"]
    assert selection.tests[0].reasons == ("runs src/shop/discounts.py:9",)


def test_an_added_import_that_nothing_reads_only_has_to_load(repo: GitRepo) -> None:
    edit_line(repo.root / "src/shop/discounts.py", 1, "from .money import format_price, to_cents")
    selection = select(load_config(repo.root))
    assert selection.fallback_files == {}
    # to_cents still comes from the same place, and format_price is not read in
    # discounts: one test that imports it tells whether the new import works.
    (only,) = selection.tests
    assert only.reasons == ("loads src/shop/discounts.py, whose import runs other code now",)
    assert only.path.startswith("tests/")


KEPT = (
    "from shop.money import format_price\n\n\n"
    "def test_kept() -> None:\n    assert format_price(0)\n\n\n"
)
GONE = "def test_gone() -> None:\n    assert format_price(100)\n\n\n"
IN_CLASS = "class TestAll:\n    def test_gone(self) -> None:\n        pass\n\n    "
TABLE = "NAMES = []\n\n\ndef listed(function):\n    NAMES.append(1)\n    return function\n\n\n"


@pytest.mark.parametrize(
    ("before", "after", "loads"),
    [
        # Nothing in the file names it: without it the file loads as before.
        pytest.param(KEPT + GONE, KEPT, False, id="only-deleted"),
        pytest.param(
            KEPT + IN_CLASS + "x = 1\n", KEPT + "class TestAll:\n    x = 1\n", False, id="method"
        ),
        pytest.param(KEPT + GONE, "import nowhere\n" + KEPT, True, id="bad-import"),
        pytest.param(
            KEPT + GONE + "ALL = [test_gone]\n", KEPT + "ALL = [test_gone]\n", True, id="named"
        ),
        # Its decorator did something the rest of the file may need.
        pytest.param(
            TABLE + KEPT + "@listed\n" + GONE + "NAMES[0]\n",
            TABLE + KEPT + "NAMES[0]\n",
            True,
            id="decorated",
        ),
    ],
)
def test_a_deleted_test_is_never_the_one_that_loads_its_file(
    repo: GitRepo, before: str, after: str, loads: bool
) -> None:
    repo.write("tests/test_two.py", before)
    repo.commit("two tests")
    build_map(repo)
    config = load_config(repo.root)
    with CoverageMap.open(config) as store, store.connection:
        # The deleted one is the quickest, which is what the choice goes by.
        store.connection.execute(
            "UPDATE test SET duration = CASE WHEN nodeid LIKE '%gone%' THEN 0.0 ELSE 1.0 END"
        )
    repo.write("tests/test_two.py", after)

    selected = select(config).nodeids
    if loads:  # the file itself, or the test that is left, whatever else
        assert {"tests/test_two.py::test_kept", "tests/test_two.py"} & set(selected)
    else:
        assert not selected


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (
            "def test_a():\n    check()\n\n\ndef test_ab():\n    check()\n",
            "def test_ab():\n    check()\n",
        ),
        (
            "class TestAll:\n    def test_a(self):\n        check()\n\n"
            "    def test_b(self):\n        check()\n",
            "class TestAll:\n    def test_b(self):\n        check()\n",
        ),
    ],
    ids=["name-inside-another", "method"],
)
def test_a_deleted_test_is_not_asked_for(repo: GitRepo, before: str, after: str) -> None:
    head = "from shop.money import format_price\n\n\ndef check():\n    assert format_price(0)\n\n\n"
    repo.write("tests/test_two.py", head + before)
    repo.commit("two tests")
    build_map(repo)
    repo.write("tests/test_two.py", head + after)
    line = (repo.root / "src/shop/money.py").read_text(encoding="utf-8")
    repo.write("src/shop/money.py", line.replace("cents / 100:.2f", "cents / 100:,.2f"))

    selected = [n for n in select(load_config(repo.root)).nodeids if n.startswith("tests/test_two")]
    assert selected in (
        ["tests/test_two.py::test_ab"],
        ["tests/test_two.py::TestAll::test_b"],
    )


def test_an_import_that_rebinds_a_name_selects_its_readers(repo: GitRepo) -> None:
    edit_line(repo.root / "src/shop/discounts.py", 1, "from .money import format_price as to_cents")
    selection = select(load_config(repo.root))
    assert selection.fallback_files == {}
    assert selection.nodeids == ["tests/test_discounts.py::test_apply_fixed_never_negative"]
    assert selection.explain(selection.nodeids[0]) == ("runs apply_fixed(), which uses to_cents",)


def test_a_rebound_constant_selects_the_tests_that_run_its_readers(repo: GitRepo) -> None:
    money = repo.root / "src/shop/money.py"
    money.write_text(
        "CENTS = 100\n\n\ndef to_cents(amount: float) -> int:\n    return round(amount * CENTS)\n"
        '\n\ndef format_price(cents: int) -> str:\n    return f"€{cents / 100:.2f}"\n',
        encoding="utf-8",
    )
    repo.commit("a constant")
    build_map(repo)
    edit_line(money, 5, "    return round(amount * CENTS) + 0")
    body_change = select(load_config(repo.root)).nodeids
    edit_line(money, 5, "    return round(amount * CENTS)")
    edit_line(money, 1, "CENTS = 1000")
    selection = select(load_config(repo.root))
    assert selection.fallback_files == {}
    assert body_change  # some tests run to_cents...
    assert selection.nodeids == body_change  # ...and exactly those read CENTS


def test_import_time_side_effect_falls_back_to_the_graph(repo: GitRepo) -> None:
    edit_line(repo.root / "src/shop/discounts.py", 1, "from .money import to_cents; print('hi')")
    selection = select(load_config(repo.root))
    assert "not followed by name" in selection.fallback_files["src/shop/discounts.py"]
    # The import graph takes over at file level, absorbing single-test hits.
    assert sorted(selection.nodeids) == [
        "tests/test_cart.py",
        "tests/test_checkout.py",
        "tests/test_discounts.py",
    ]
    assert selection.explain("tests/test_discounts.py")[0].startswith(
        "depends on shop.discounts (file level: changes code that runs at import time (line 1)"
    )


def test_signature_change_selects_callers_only(repo: GitRepo) -> None:
    edit_line(
        repo.root / "src/shop/discounts.py",
        8,
        "def apply_fixed(cents: int, amount: float = 0) -> int:",
    )
    selection = select(load_config(repo.root))
    assert selection.fallback_files == {}
    assert selection.nodeids == ["tests/test_discounts.py::test_apply_fixed_never_negative"]


def test_new_files_are_handled_by_the_graph(repo: GitRepo) -> None:
    repo.write("src/shop/tax.py", "def vat(cents: int) -> int:\n    return cents\n")
    repo.write(
        "tests/test_tax.py",
        "from shop.tax import vat\n\n\ndef test_vat() -> None:\n    assert vat(1) == 1\n",
    )
    selection = select(load_config(repo.root))
    assert sorted(selection.nodeids) == ["tests/test_tax.py"]


def test_map_older_than_base_uses_changes_since_base(repo: GitRepo) -> None:
    edit_line(repo.root / "src/shop/money.py", 6, '    return f"EUR {cents / 100:.2f}"')
    repo.commit("change format")
    # The map predates the commit; its line numbers still come from the map's commit.
    since_parent = select(load_config(repo.root), base="HEAD~1")
    assert sorted(since_parent.nodeids) == [
        "tests/test_checkout.py::test_receipt",
        "tests/test_money.py::test_format_price",
    ]
    # Nothing changed since HEAD itself, so nothing needs to run.
    assert select(load_config(repo.root), base="HEAD").tests == []


def test_base_older_than_the_map(repo: GitRepo) -> None:
    base = repo.git("rev-parse", "HEAD")
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return max(1, cents - to_cents(amount))")
    repo.commit("tweak")
    build_map(repo)
    # Clean tree, map built on the new commit: the change since base is already in the map.
    selection = select(load_config(repo.root), base=base)
    assert sorted(selection.nodeids) == ["tests/test_discounts.py::test_apply_fixed_never_negative"]


def test_map_stays_line_level_on_another_history(repo: GitRepo) -> None:
    # Changes are found by content, so a rewritten history changes nothing.
    repo.git("checkout", "--quiet", "--orphan", "rewrite")
    repo.commit("rewritten history")
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return 0")
    selection = select(load_config(repo.root))
    assert selection.strategy == "coverage+static"
    assert selection.nodeids == ["tests/test_discounts.py::test_apply_fixed_never_negative"]


def test_no_changes_selects_nothing(repo: GitRepo) -> None:
    selection = select(load_config(repo.root))
    assert selection.tests == []
    assert selection.changed_files == []


def test_every_selected_test_has_a_reason(repo: GitRepo) -> None:
    edit_line(repo.root / "src/shop/money.py", 2, "    return int(amount * 100)")
    repo.write("tests/test_new.py", "def test_new() -> None:\n    pass\n")
    selection = select(load_config(repo.root))
    assert selection.tests
    assert all(test.reasons for test in selection.tests)
    assert selection.explain("tests/test_new.py") == ("test file changed",)
    assert selection.explain("tests/not_selected.py") == ()


def test_to_dict_is_json_ready(repo: GitRepo) -> None:
    import json

    edit_line(repo.root / "src/shop/money.py", 6, "    return str(cents)")
    data = select(load_config(repo.root)).to_dict()
    assert json.loads(json.dumps(data)) == data
    assert data["strategy"] == "coverage+static"
    assert data["tests"][0]["reasons"]


def _configure(repo: GitRepo, body: str) -> None:
    pyproject = repo.root / "pyproject.toml"
    pyproject.write_text(pyproject.read_text() + "\n[tool.impacta]\n" + body)
    repo.commit("configure impacta")
    build_map(repo)


def test_ignored_files_are_skipped(repo: GitRepo) -> None:
    _configure(repo, 'ignore = ["docs/*", "src/shop/data/*"]\n')
    repo.write("docs/guide.md", "# guide\n")
    repo.write("src/shop/data/tax_rates.json", '{"IT": 22, "FR": 20, "DE": 19, "ES": 21}\n')
    selection = select(load_config(repo.root))
    assert selection.ignored_files == ["docs/guide.md", "src/shop/data/tax_rates.json"]
    assert selection.unmapped_files == []
    assert selection.tests == []


def test_always_run_tests_are_added(repo: GitRepo) -> None:
    _configure(repo, 'always-run = ["tests/test_strings.py::test_slugify"]\n')
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return 0")
    selection = select(load_config(repo.root))
    assert selection.explain("tests/test_strings.py::test_slugify") == ("always run (configured)",)


def test_always_run_needs_a_change(repo: GitRepo) -> None:
    _configure(repo, 'always-run = ["tests/test_strings.py"]\n')
    assert select(load_config(repo.root)).tests == []


def test_a_module_no_test_imports_selects_nothing(repo: GitRepo) -> None:
    legacy = repo.root / "src/shop/legacy.py"
    legacy.write_text("def old() -> int:\n    return 1\n", encoding="utf-8")
    repo.commit("an unused module")
    build_map(repo)
    edit_line(legacy, 2, "    return 2")
    selection = select(load_config(repo.root))
    assert selection.never_imported == ["src/shop/legacy.py"]
    assert selection.fallback_files == {}
    assert selection.nodeids == []


def test_a_partial_map_does_not_vouch_for_unimported_modules(repo: GitRepo) -> None:
    legacy = repo.root / "src/shop/legacy.py"
    legacy.write_text("def old() -> int:\n    return 1\n", encoding="utf-8")
    repo.commit("an unused module")
    build_map(repo)
    config = load_config(repo.root)
    with CoverageMap.open(config) as store:
        store.set_meta("complete", "0")
    edit_line(legacy, 2, "    return 2")
    selection = select(config)
    assert selection.never_imported == []
    assert selection.fallback_files == {"src/shop/legacy.py": "not in the coverage map"}


def test_an_older_map_reads_an_edited_test_file_as_it_was_then(git_repo: GitRepo) -> None:
    """Old line numbers count from the map's commit, so the old source must too."""
    copy_sample_project(git_repo.root / "_sample")
    for item in (git_repo.root / "_sample").iterdir():
        item.rename(git_repo.root / item.name)
    (git_repo.root / "_sample").rmdir()
    git_repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    git_repo.write(
        "tests/test_shift.py",
        "import pytest\n"
        "\n\n"
        "def test_two():\n"
        "    assert True\n"
        "\n\n"
        "@pytest.fixture\n"
        "def value():\n"
        "    v = 1\n"
        "    v += 1\n"
        "    return v\n"
        "\n\n"
        "def test_one(value):\n"
        "    assert value == 2\n",
    )
    git_repo.commit("map commit")
    build_map(git_repo)
    # A later commit grows test_two, so every line below it moves down.
    shifted = (
        (git_repo.root / "tests/test_shift.py")
        .read_text()
        .replace("    assert True\n", "    assert True\n    assert 1\n    assert 2\n    assert 3\n")
    )
    git_repo.write("tests/test_shift.py", shifted)
    git_repo.commit("longer test_two")
    # Now the fixture loses a line: test_one fails, test_two is untouched.
    git_repo.write("tests/test_shift.py", shifted.replace("    v += 1\n", ""))
    selection = select(load_config(git_repo.root), base="HEAD")
    assert any(
        n.startswith("tests/test_shift.py") and "test_two" not in n for n in selection.nodeids
    ), selection.nodeids


def test_a_line_deleted_from_a_fixture_selects_its_tests(git_repo: GitRepo) -> None:
    copy_sample_project(git_repo.root / "_sample")
    for item in (git_repo.root / "_sample").iterdir():
        item.rename(git_repo.root / item.name)
    (git_repo.root / "_sample").rmdir()
    git_repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    source = (
        "import pytest\n\n\n"
        "def test_two():\n    assert True\n\n\n"
        "@pytest.fixture\ndef value():\n    v = 1\n    v += 1\n    return v\n\n\n"
        "def test_one(value):\n    assert value == 2\n"
    )
    git_repo.write("tests/test_shift.py", source)
    git_repo.commit("map commit")
    build_map(git_repo)
    git_repo.write("tests/test_shift.py", source.replace("    v += 1\n", ""))
    selection = select(load_config(git_repo.root), base="HEAD")
    assert "tests/test_shift.py::test_two" not in selection.nodeids
    assert any(n.startswith("tests/test_shift.py") for n in selection.nodeids), selection.nodeids
