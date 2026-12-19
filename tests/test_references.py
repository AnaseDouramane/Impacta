from pathlib import Path, PurePosixPath

from helpers import GitRepo, build_map, sample_repo_with_map
from impacta.config import load_config
from impacta.engine import select
from impacta.references import find_references, python_files


def test_python_files_and_references(sample_project: Path) -> None:
    files = python_files(sample_project, ["src", "tests"])
    assert PurePosixPath("src/shop/config.py") in files
    references = find_references(
        sample_project, ["src/shop/data/tax_rates.json", "x/unused.yaml"], files
    )
    assert references == {
        "src/shop/data/tax_rates.json": ["src/shop/config.py"],
        "x/unused.yaml": [],
    }


def test_data_file_change_selects_tests_through_the_reading_module(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    (repo.root / "src/shop/data/tax_rates.json").write_text('{"IT": 22, "FR": 20, "DE": 21}\n')
    selection = select(load_config(repo.root))
    # The two tests that run the line of shop/config.py naming the file.
    assert sorted(selection.nodeids) == [  # in the order of their durations
        "tests/test_checkout.py::test_receipt",
        "tests/test_checkout.py::test_total_with_tax",
    ]
    assert selection.explain("tests/test_checkout.py::test_receipt") == (
        "runs the lines of src/shop/config.py that name src/shop/data/tax_rates.json",
        "read src/shop/data/tax_rates.json while running",
    )
    assert selection.untraced_changes == []


def test_fixture_named_by_a_test_file(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    repo.write("tests/data/prices.csv", "mug,10\n")
    repo.write(
        "tests/test_prices.py",
        "from pathlib import Path\n\n\ndef test_prices() -> None:\n"
        "    assert (Path(__file__).parent / 'data' / 'prices.csv').exists()\n",
    )
    repo.commit("prices fixture")
    repo.write("tests/data/prices.csv", "mug,11\n")
    selection = select(load_config(repo.root), base="HEAD")
    # The test is new to the map too; both reasons go to the file.
    assert "reads tests/data/prices.csv" in selection.explain("tests/test_prices.py")


def test_unreferenced_changes_are_untraced(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    repo.write("src/shop/data/currencies.yaml", "EUR: 1\n")
    selection = select(load_config(repo.root))
    assert selection.tests == []
    assert selection.untraced_changes == ["src/shop/data/currencies.yaml"]


def test_a_fixture_is_found_through_the_directory_tests_name(tmp_path: Path) -> None:
    (tmp_path / "tests" / "hooks-pre" / "hooks").mkdir(parents=True)
    (tmp_path / "tests" / "hooks-pre" / "hooks" / "pre_gen.py").write_text("x = 1\n")
    (tmp_path / "tests" / "test_hooks.py").write_text("PARAMS = ['hooks-pre']\n")
    (tmp_path / "tests" / "test_other.py").write_text("PARAMS = ['hooks']\n")
    candidates = [PurePosixPath("tests/test_hooks.py"), PurePosixPath("tests/test_other.py")]
    found = find_references(tmp_path, ["tests/hooks-pre/hooks/pre_gen.py"], candidates, ["tests"])
    # "hooks" is too plain a word to count; "hooks-pre" is not.
    assert found == {"tests/hooks-pre/hooks/pre_gen.py": ["tests/test_hooks.py"]}


def test_a_test_root_is_found_by_its_name_without_the_test_prefix(tmp_path: Path) -> None:
    """Sphinx: ``tests/roots/test-footnotes`` is ``testroot='footnotes'``."""
    root = tmp_path / "tests" / "roots" / "test-footnotes"
    root.mkdir(parents=True)
    (root / "index.rst").write_text("Title\n=====\n")
    (tmp_path / "tests" / "test_latex.py").write_text(
        "@pytest.mark.sphinx('latex', testroot='footnotes')\ndef test_a(app): ...\n"
    )
    (tmp_path / "tests" / "test_html.py").write_text(
        "def test_b(app):\n    assert (app.outdir / 'index.rst').exists()  # footnotes\n"
    )
    candidates = [PurePosixPath("tests/test_latex.py"), PurePosixPath("tests/test_html.py")]
    changed = "tests/roots/test-footnotes/index.rst"
    found = find_references(tmp_path, [changed], candidates, ["tests"])
    # index.rst is in every root: the folder decides, not the common file name.
    assert found == {changed: ["tests/test_latex.py"]}


def test_a_data_file_selects_the_case_named_after_it() -> None:
    """pylint: test_functional[match_class_pattern] reads match_class_pattern.txt."""
    from impacta.engine import _tests_for_data_file

    known = [
        "tests/test_functional.py::test_functional[match_class_pattern]",
        "tests/test_functional.py::test_functional[match_pattern]",
        "tests/test_functional.py::test_functional[other-match_class_pattern_2]",
        "tests/test_functional.py::test_all_files_have_output",
        "tests/test_functional.py::test_minimal[1]",
    ]
    chosen = _tests_for_data_file(
        "tests/test_functional.py", "tests/functional/m/match_class_pattern.txt", known
    )
    assert chosen == [
        "tests/test_functional.py::test_functional[match_class_pattern]",
        # Tests with no case of that name may read every file: they run whole.
        "tests/test_functional.py::test_all_files_have_output",
        "tests/test_functional.py::test_minimal",
    ]
    # A file just added is likely a new case: looked for by name at collection
    # (see cases_found), the whole function if none matches.
    assert _tests_for_data_file(
        "tests/test_functional.py", "tests/functional/m/brand_new.txt", known, new=True
    ) == [
        "tests/test_functional.py::test_functional[brand_new]",
        "tests/test_functional.py::test_all_files_have_output",
        "tests/test_functional.py::test_minimal[brand_new]",
    ]
    # Without the map's tests, the whole file.
    assert _tests_for_data_file("tests/test_functional.py", "x/match.txt", []) == [
        "tests/test_functional.py"
    ]


def test_test_data_nothing_names_goes_to_the_tests_beside_it() -> None:
    from impacta.engine import _nearest_tests

    tests = {
        "tests/primer/test_comparator.py",
        "tests/primer/test_primer.py",
        "tests/test_other.py",
        "tests/deep/sub/test_x.py",
    }
    assert _nearest_tests("tests/primer/cases/one/main.json", tests) == [
        "tests/primer/test_comparator.py",
        "tests/primer/test_primer.py",
    ]
    assert _nearest_tests("tests/data/x.csv", tests) == ["tests/test_other.py"]


def test_a_data_file_named_inside_a_function_selects_the_tests_running_that_line(
    git_repo: GitRepo,
) -> None:
    repo = sample_repo_with_map(git_repo)
    (repo.root / "src/shop/rates.json").write_text('{"vat": 20}\n')
    money = repo.root / "src/shop/money.py"
    money.write_text(
        money.read_text()
        + "\n\ndef vat():\n"
        + "    import json, pathlib\n"
        + "    path = pathlib.Path(__file__).with_name('rates.json')\n"
        + "    return json.loads(path.read_text())['vat']\n"
    )
    (repo.root / "tests/test_vat.py").write_text(
        "from shop.money import vat\n\n\ndef test_vat():\n    assert vat() == 20\n"
    )
    repo.commit("vat")
    build_map(repo)
    (repo.root / "src/shop/rates.json").write_text('{"vat": 22}\n')
    selection = select(load_config(repo.root))
    # Not every test importing shop.money: only the one running the line.
    assert selection.nodeids == ["tests/test_vat.py::test_vat"]


def test_a_path_into_another_folder_names_that_folder_not_this_one(tmp_path: Path) -> None:
    # pylint's test_self.py lints functional/a/arguments.py: a change to another
    # functional test is not for it; test_functional.py walks the whole folder.
    for name, text in {
        "tests/test_self.py": (
            "from os.path import join\nHERE = 'x'\n\n\ndef test_a():\n"
            "    lint(join(HERE, 'functional', 'a', 'arguments.py'))\n"
        ),
        "tests/test_config.py": (
            "HERE = 'x'\n\n\ndef test_b():\n    load(HERE / 'functional' / 'toml' / 'a.toml')\n"
        ),
        "tests/test_functional.py": (
            "from pathlib import Path\nDIR = Path(__file__).parent / 'functional'\n"
        ),
        "tests/test_fstring.py": (
            "def test_c(name):\n    open(f'{HERE}/functional/ext/{name}.py')\n"
        ),
    }.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    candidates = [
        PurePosixPath(n)
        for n in (
            "tests/test_self.py",
            "tests/test_config.py",
            "tests/test_functional.py",
            "tests/test_fstring.py",
        )
    ]
    changed = "tests/functional/ext/for_any_all/for_any_all.py"
    found = find_references(tmp_path, [changed], candidates, ["tests"])
    assert sorted(found[changed]) == ["tests/test_fstring.py", "tests/test_functional.py"]
    other = "tests/functional/a/arguments.py"
    found = find_references(tmp_path, [other], candidates, ["tests"])
    assert "tests/test_self.py" in found[other]


def test_a_guessed_case_is_found_at_collection_or_the_function_runs_whole() -> None:
    from impacta.coverage_plugin import cases_found

    collected = [
        "t.py::test_functional[bad_dunder_name]",
        "t.py::test_functional[bad_dunder_name_py39]",
        "t.py::test_functional[other-new_case-1]",
        "t.py::test_plain",
    ]
    wanted = {"t.py::test_functional[bad_dunder_name_py39]", "t.py::test_plain"}
    assert cases_found(wanted, collected) == wanted  # there it is
    assert cases_found({"t.py::test_functional[new_case]"}, collected) == {
        "t.py::test_functional[other-new_case-1]"  # a case named after it
    }
    assert cases_found({"t.py::test_functional[unknown]"}, collected) == {
        "t.py::test_functional"  # none: every case
    }
