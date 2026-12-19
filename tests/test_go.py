import shutil
import subprocess
from pathlib import Path, PurePosixPath

import pytest

from helpers import GitRepo, edit_line
from impacta.config import Config, load_config
from impacta.engine import select
from impacta.git import ChangedFile
from impacta.languages import language_for
from impacta.languages.go import GoLanguage, _plan, module_path
from impacta.runs import run_selection
from impacta.store import CoverageMap


def _has_go() -> bool:
    """The Go toolchain, not just any program named go."""
    if shutil.which("go") is None:
        return False
    try:
        out = subprocess.run(["go", "version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return out.stdout.startswith("go version go")


pytestmark = pytest.mark.skipif(not _has_go(), reason="needs the Go toolchain")

GO_PROJECT = Path(__file__).parent / "fixtures" / "go_project"
ALL_TESTS = {
    "cart/cart_test.go::TestCount",
    "cart/cart_test.go::TestTotal",
    "cart/example_test.go::ExampleCount",
    "money/money_test.go::TestCurrency",
    "money/money_test.go::TestToCents",
}


def go_repo(repo: GitRepo) -> GitRepo:
    shutil.copytree(GO_PROJECT, repo.root, dirs_exist_ok=True)
    repo.write(".gitignore", ".impacta/\n")
    repo.commit("shop")
    return repo


def build_map(config: Config) -> None:
    language = language_for(config)
    run = language.run_with_coverage(config)
    with CoverageMap.open(config) as store:
        snapshot = language.read_coverage(run, config)
        store.replace_all(snapshot, config.root, run.results, complete=True)
        store.stamp(config.root)


@pytest.fixture
def shop(git_repo: GitRepo) -> GitRepo:
    repo = go_repo(git_repo)
    build_map(load_config(repo.root))
    return repo


def selected(repo: GitRepo) -> set[str]:
    return set(select(load_config(repo.root)).nodeids)


def test_a_go_module_is_a_go_project(git_repo: GitRepo) -> None:
    config = load_config(go_repo(git_repo).root)
    assert config.language == "go"
    assert config.source_paths == (".",)
    assert config.test_paths == (".",)
    assert module_path(config.root) == "example.com/shop"


def test_impacta_toml_settings_win(git_repo: GitRepo) -> None:
    repo = go_repo(git_repo)
    repo.write("impacta.toml", 'source-paths = ["money"]\nalways-run = ["cart"]\n')
    config = load_config(repo.root)
    assert config.language == "go"
    assert config.source_paths == ("money",)
    assert config.always_run == ("cart",)


def test_files_modules_and_tests(git_repo: GitRepo) -> None:
    config = load_config(go_repo(git_repo).root)
    go = language_for(config)
    assert [str(p) for p in go.test_files(config.root, config.test_paths)] == [
        "cart/cart_test.go",
        "cart/example_test.go",
        "money/money_test.go",
    ]
    assert go.module_for_path("money/money.go", config) == "example.com/shop/money"
    assert go.module_for_path("money/money_test.go", config) is None
    assert go.module_for_path("README.md", config) is None
    source = (GO_PROJECT / "cart/cart_test.go").read_text()
    assert go.tests_in_file(source) == ["TestTotal", "TestCount"]


def test_the_package_graph(git_repo: GitRepo) -> None:
    config = load_config(go_repo(git_repo).root)
    analysis = language_for(config).analyze(config)
    graph = analysis.graph
    assert set(graph.modules) == {
        "example.com/shop/money",
        "example.com/shop/cart",
        "example.com/shop/tax",
    }
    assert graph.imports_of("example.com/shop/cart") == {"example.com/shop/money"}
    assert graph.affected_by(["example.com/shop/money"]) == {
        "example.com/shop/money",
        "example.com/shop/cart",
    }
    reach = analysis.reach_of_test_file(PurePosixPath("cart/example_test.go"))
    assert reach == {"example.com/shop/cart", "example.com/shop/money"}


def test_the_map_holds_each_test_and_the_lines_it_runs(shop: GitRepo) -> None:
    config = load_config(shop.root)
    with CoverageMap.open(config) as store:
        assert set(store.tests_covering("money/money.go", {17})) == {
            "money/money_test.go::TestToCents",
            "cart/cart_test.go::TestTotal",
        }
        assert set(store.tests_covering("cart/cart.go", {16})) == {
            "cart/cart_test.go::TestCount",
            "cart/example_test.go::ExampleCount",
        }
        # Package initialisation and declarations are kept apart from the tests.
        assert {7, 9, 12} <= store.import_time_lines("money/money.go")
        assert store.tests_covering("money/money.go", {12}) == {}
        # A package no test imports is still known, so a change to it selects nothing.
        assert store.has_file("tax/tax.go")


def test_a_changed_function_body_selects_the_tests_that_run_it(shop: GitRepo) -> None:
    edit_line(shop.root / "money/money.go", 17, "\treturn int(math.Round(price*100)) + 0")
    assert selected(shop) == {"money/money_test.go::TestToCents", "cart/cart_test.go::TestTotal"}


def test_a_package_variable_falls_back_to_the_package_graph(shop: GitRepo) -> None:
    edit_line(shop.root / "money/money.go", 7, 'var Currency = "USD"')
    selection = select(load_config(shop.root))
    assert set(selection.nodeids) == {
        "money/money_test.go",
        "cart/cart_test.go",
        "cart/example_test.go",
    }
    assert "money/money.go" in selection.fallback_files


def test_a_package_no_test_imports_selects_nothing(shop: GitRepo) -> None:
    edit_line(shop.root / "tax/tax.go", 6, "\treturn 0.21")
    assert selected(shop) == set()


def test_an_edit_inside_a_test_runs_that_test(shop: GitRepo) -> None:
    edit_line(shop.root / "cart/cart_test.go", 16, "\tif got := Count(items()); got != 2+0 {")
    assert selected(shop) == {"cart/cart_test.go::TestCount"}


def test_an_edit_to_shared_test_code_runs_the_package_tests(shop: GitRepo) -> None:
    edit_line(shop.root / "cart/cart_test.go", 6, "\treturn []float64{1.5, 2.25, 0}")
    assert selected(shop) == {"cart/cart_test.go", "cart/example_test.go"}


def test_go_mod_runs_everything(shop: GitRepo) -> None:
    edit_line(shop.root / "go.mod", 3, "go 1.22")
    selection = select(load_config(shop.root))
    assert selection.needs_full_suite
    assert selection.full_suite_reasons == [
        "go.mod changed: dependencies or the Go version can affect every test"
    ]


def test_without_a_map_the_graph_decides(git_repo: GitRepo) -> None:
    repo = go_repo(git_repo)
    edit_line(repo.root / "cart/cart.go", 17, "\treturn len(prices) + 0")
    assert selected(repo) == {"cart/cart_test.go", "cart/example_test.go"}


def test_running_the_selection_updates_the_map(shop: GitRepo) -> None:
    edit_line(shop.root / "money/money_test.go", 6, "\tif got := ToCents(1.234); got != 124 {")
    config = load_config(shop.root)
    selection = select(config)
    assert selection.nodeids == ["money/money_test.go::TestToCents"]
    report = run_selection(config, selection)
    assert (report.passed, report.failed) == (0, 1)
    assert report.failures[0]["nodeid"] == "money/money_test.go::TestToCents"
    assert "ToCents(1.234) = 123" in report.failures[0]["message"]
    with CoverageMap.open(config) as store:
        assert store.test_results()["money/money_test.go::TestToCents"].outcome == "failed"


def test_a_package_that_does_not_build_fails_its_tests(git_repo: GitRepo) -> None:
    repo = go_repo(git_repo)
    edit_line(repo.root / "cart/cart.go", 17, "\treturn len(prices) +")
    config = load_config(repo.root)
    run = language_for(config).run_with_coverage(config)
    assert run.results["cart/cart_test.go::TestCount"].outcome == "failed"
    assert run.results["money/money_test.go::TestToCents"].outcome == "passed"
    assert run.returncode == 1


def test_plan_reads_test_ids() -> None:
    from impacta.languages.go import GoFile, GoModule

    funcs = tuple(
        {"name": n, "signature": [i, i], "body": [i, i + 1], "test": True}
        for i, n in enumerate(("TestA", "TestB"), start=3)
    )
    module = GoModule("m", {"p/a_test.go": GoFile("p", (), funcs, ())})
    files = [PurePosixPath("p/a_test.go")]
    assert _plan(module, files, []) == {"p": {"p/a_test.go": ["TestA", "TestB"]}}
    assert _plan(module, files, ["p/a_test.go::TestB"]) == {"p": {"p/a_test.go": ["TestB"]}}
    assert _plan(module, files, ["p/a_test.go::TestB", "p/a_test.go"]) == {
        "p": {"p/a_test.go": ["TestA", "TestB"]}
    }
    assert _plan(module, files, ["elsewhere_test.go::TestX"]) == {}


def test_runner_arguments_and_rule_files() -> None:
    go = GoLanguage()
    assert go.runs_whole_suite(["-test.v"])
    assert not go.runs_whole_suite(["-test.run=TestA"])
    assert not go.runs_whole_suite(["-test.short"])
    assert go.is_rule_file("go.sum")
    assert go.full_suite_reasons([ChangedFile("go.sum", "modified")]) == []
