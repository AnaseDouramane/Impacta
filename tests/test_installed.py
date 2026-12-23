"""Projects whose tests import an installed copy of them (``pip install .``, without -e)."""

import compileall
import shutil
import sys
import sysconfig
from pathlib import Path

import pytest

from helpers import GitRepo
from impacta.ci import run_ci
from impacta.config import load_config
from impacta.coverage import run_with_coverage
from impacta.engine import EngineSelection, select
from impacta.installed import Copy, InstalledCode, SourceFinder, compare, find_copies
from impacta.languages import language_for
from impacta.recording import Recorded, finish_run, start_build, start_run
from impacta.runs import run_selection
from impacta.store import CoverageMap

MONEY = "def price(x):\n    return x * 2\n\n\ndef tax(x):\n    return x + 1\n"
CLI = "import sys\n\nfrom shop.money import tax\n\nprint(tax(int(sys.argv[1])))\n"
TESTS = """\
import subprocess
import sys
from importlib.resources import files

from shop.money import price


def test_price():
    assert price(2) == 4


def test_command():
    done = subprocess.run([sys.executable, "-m", "shop.cli", "2"], capture_output=True, text=True)
    assert done.stdout.strip() == "3"


def test_data():
    assert files("shop").joinpath("rates" + ".txt").read_text() == "7"


def test_other():
    assert True
"""


PRICE_TEST = "def test_price():\n    assert price(2) == 4\n"


class Shop:
    """A project, and the folder its copy is installed in."""

    def __init__(self, repo: GitRepo, site: Path) -> None:
        self.repo = repo
        self.site = site

    def write(self, path: str, content: str) -> None:
        self.repo.write(path, content)

    def install(self) -> None:
        shutil.rmtree(self.site / "shop", ignore_errors=True)
        skip = shutil.ignore_patterns("__pycache__")
        shutil.copytree(self.repo.root / "src/shop", self.site / "shop", ignore=skip)

    def build(self) -> Recorded:
        config = load_config(self.repo.root)
        start = start_build(config)
        run = run_with_coverage(config)
        snapshot = language_for(config).read_coverage(run, config)
        return finish_run(
            config, start, run.results, snapshot, collection=run.collection, whole_suite=True
        )

    def select(self) -> EngineSelection:
        return select(load_config(self.repo.root), runner=sys.executable)

    def ids(self) -> list[str]:
        selection = self.select()
        assert not selection.needs_full_suite, selection.full_suite_reasons
        return [nodeid.partition("::")[2] for nodeid in selection.nodeids]


@pytest.fixture
def shop(git_repo: GitRepo, tmp_path_factory: pytest.TempPathFactory, monkeypatch: object) -> Shop:
    assert isinstance(monkeypatch, pytest.MonkeyPatch)
    site = tmp_path_factory.mktemp("env") / "site-packages"
    site.mkdir()
    monkeypatch.setenv("PYTHONPATH", str(site))
    project = Shop(git_repo, site)
    git_repo.write("pyproject.toml", '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n')
    git_repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    git_repo.write("src/shop/__init__.py")
    git_repo.write("src/shop/money.py", MONEY)
    git_repo.write("src/shop/cli.py", CLI)
    git_repo.write("src/shop/rates.txt", "7")
    git_repo.write("tests/test_shop.py", TESTS)
    git_repo.commit("shop")
    project.install()
    return project


def test_changes_select_the_tests_that_run_the_copy(shop: Shop) -> None:
    assert shop.build().action == "built"
    assert shop.ids() == []

    shop.write("src/shop/money.py", MONEY.replace("x * 2", "x * 3"))
    shop.install()
    assert shop.ids() == ["test_price"]

    shop.write("src/shop/money.py", MONEY.replace("x + 1", "x + 2"))
    shop.install()
    assert shop.ids() == ["test_command"]  # runs the copy in a child process


def test_package_data_read_from_the_copy(shop: Shop) -> None:
    shop.build()
    shop.write("src/shop/rates.txt", "8")
    shop.install()
    assert shop.ids() == ["test_data"]


def test_ci_run_fails_when_the_change_breaks_a_test(shop: Shop) -> None:
    shop.build()
    shop.write("src/shop/money.py", MONEY.replace("x * 2", "x * 3"))
    shop.install()
    result = run_ci(load_config(shop.repo.root), "HEAD", mode="selected", env={})
    assert result.mode == "selected"
    assert result.exit_code == 1


def test_a_run_of_the_copy_moves_the_map_forward(shop: Shop) -> None:
    shop.build()
    shop.write("src/shop/money.py", "# prices\n" + MONEY.replace("x * 2", "2 * x"))
    shop.install()
    report = run_selection(load_config(shop.repo.root), shop.select())
    assert report.map_note == ""
    assert shop.ids() == []
    shop.write("src/shop/money.py", "# prices\n" + MONEY.replace("x * 2", "x * 3"))
    shop.install()
    assert shop.ids() == ["test_price"]


def test_change_that_was_not_installed(shop: Shop) -> None:
    """The tests run the old code: say so, and do not take the change for tested."""
    shop.build()
    shop.write("src/shop/money.py", MONEY.replace("x * 2", "x * 3"))
    selection = shop.select()
    assert selection.outdated_copies == ["src/shop/money.py"]
    assert "src/shop/money.py" in selection.warning
    report = run_selection(load_config(shop.repo.root), selection)
    assert report.failed == 0
    assert "installed copy" in report.map_note

    shop.install()
    assert shop.ids() == ["test_price"]
    assert run_selection(load_config(shop.repo.root), shop.select()).failed == 1


def test_map_built_while_the_copy_was_outdated(shop: Shop) -> None:
    shop.write("src/shop/money.py", MONEY.replace("x * 2", "x * 3"))
    assert shop.build().action == "built"
    assert shop.ids() == []  # nothing changed on either side
    shop.install()  # the source did not change since the map, but what the tests run did
    assert "installed copy" in shop.select().full_suite_reasons[0]


def test_copy_replaced_by_another_version(shop: Shop) -> None:
    shop.build()
    (shop.site / "shop/money.py").write_text(MONEY.replace("x * 2", "x * 5"), encoding="utf-8")
    reasons = shop.select().full_suite_reasons
    assert len(reasons) == 1 and "src/shop/money.py" in reasons[0]


def test_file_the_build_writes_differently(shop: Shop) -> None:
    """A version file filled in by the build: other files are still selected for precisely."""

    def install() -> None:
        shop.install()
        (shop.site / "shop/__init__.py").write_text('VERSION = "1.0"\n', encoding="utf-8")

    install()
    shop.build()
    shop.write("src/shop/money.py", MONEY.replace("x * 2", "x * 3"))
    install()
    assert shop.ids() == ["test_price"]
    run_selection(load_config(shop.repo.root), shop.select())
    shop.write("src/shop/__init__.py", "# version\n")
    install()
    assert "src/shop/__init__.py" in shop.select().full_suite_reasons[0]


def test_copy_that_cannot_be_measured_leaves_no_map(shop: Shop) -> None:
    compiled = shop.site / "shop"
    compileall.compile_dir(str(compiled), legacy=True, quiet=1)
    (compiled / "money.py").unlink()  # only money.pyc is left, as a compiled module would be
    recorded = shop.build()
    assert recorded.action == "kept"
    assert "cannot be measured" in recorded.detail
    assert shop.select().strategy == "static"  # still no map: CI runs everything


def test_package_installed_under_another_name(shop: Shop) -> None:
    """The source folder is not named like the package: nothing links the two."""
    shop.write("pyproject.toml", '[project]\nname = "shop"\nversion = "1"\n')
    (shop.repo.root / "src/shop").rename(shop.repo.root / "src/lib")
    info = shop.site / "shop-1.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: shop\nVersion: 1\n")
    (info / "RECORD").write_text("shop/__init__.py,,\nshop/money.py,,\nshop/cli.py,,\n")
    recorded = shop.build()
    assert recorded.action == "kept"
    assert "cannot be measured" in recorded.detail


def _egg_info(shop: Shop, *files: str) -> None:
    """What setuptools leaves in the project when it is installed with -e."""
    shop.write("shop.egg-info/PKG-INFO", "Metadata-Version: 2.1\nName: shop\nVersion: 1\n")
    shop.write("shop.egg-info/SOURCES.txt", "\n".join(files))


def test_project_installed_in_place_with_setuptools(shop: Shop) -> None:
    """The egg-info in the project lists its own files, and does not say -e."""
    shutil.rmtree(shop.site / "shop")
    (shop.repo.root / "src/shop").rename(shop.repo.root / "shop")
    (shop.repo.root / "src").rmdir()  # or it would be taken for the source folder
    shop.write("pyproject.toml", '[project]\nname = "shop"\nversion = "1"\n')
    _egg_info(shop, "shop/__init__.py", "shop/money.py", "shop/cli.py", "tests/test_shop.py")
    recorded = shop.build()
    assert recorded.action == "built", recorded.detail
    shop.write("shop/money.py", MONEY.replace("x * 2", "x * 3"))
    assert "test_price" in shop.ids()


def test_egg_info_does_not_hide_an_installed_copy(shop: Shop) -> None:
    shop.write("pyproject.toml", '[project]\nname = "shop"\nversion = "1"\n')
    (shop.repo.root / "src/shop").rename(shop.repo.root / "src/lib")
    _egg_info(shop, "src/lib/__init__.py", "src/lib/money.py")
    info = shop.site / "shop-1.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: shop\nVersion: 1\n")
    (info / "RECORD").write_text("shop/__init__.py,,\nshop/money.py,,\nshop/cli.py,,\n")
    recorded = shop.build()
    assert recorded.action == "kept"
    assert "cannot be measured" in recorded.detail


def test_copy_no_test_runs_does_not_count(shop: Shop) -> None:
    """The sources come first on the path: an old copy next to them changes nothing."""
    shop.write("tests/test_shop.py", "from shop.money import price\n\n\n" + PRICE_TEST)
    shop.write(
        "pyproject.toml",
        '[tool.pytest.ini_options]\ntestpaths = ["tests"]\npythonpath = ["src"]\n',
    )
    shop.write("src/shop/money.py", MONEY.replace("x * 2", "2 * x"))
    shop.build()
    shop.write("src/shop/money.py", MONEY.replace("x * 2", "x * 3"))
    assert shop.ids() == ["test_price"]
    assert shop.select().warning == ""


def test_map_holds_project_paths_only(shop: Shop) -> None:
    shop.build()
    with CoverageMap.open(load_config(shop.repo.root)) as store:
        measured = {"src/shop/cli.py", "src/shop/money.py", "tests/test_shop.py"}
        assert measured <= set(store.file_hashes()) <= {*measured, "src/shop/__init__.py"}
        code = store.installed_code()
    assert code is not None
    assert list(code.copies.values()) == ["src/shop"]
    assert start_run(load_config(shop.repo.root)).owed == {}


# --- finding the copies ---------------------------------------------------------


def _tree(root: Path, *files: str) -> Path:
    for file in files:
        path = root / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
    return root


def _found(copies: list[Copy], site: Path, root: Path) -> dict[str, str]:
    return {
        Path(c.installed).relative_to(site).as_posix(): Path(c.source).relative_to(root).as_posix()
        for c in copies
    }


def test_find_copies(tmp_path: Path) -> None:
    root = _tree(
        tmp_path / "project",
        "src/shop/__init__.py",
        "src/single.py",
        "src/space/ours/__init__.py",
        "src/space/loose.py",
        "src/not_installed/__init__.py",
    )
    site = _tree(
        tmp_path / "site-packages",
        "shop/__init__.py",
        "single.py",
        "space/ours/__init__.py",
        "space/theirs/__init__.py",
        "space/loose.py",
        "other/__init__.py",
    )
    copies = find_copies([str(root / "src")], ["", str(root / "src"), str(site)], root)
    assert _found(copies, site, root) == {
        "shop": "src/shop",
        "single.py": "src/single.py",
        "space/ours": "src/space/ours",
        "space/loose.py": "src/space/loose.py",
    }
    assert {copy.module for copy in copies} == {"", "single", "space.loose"}


def test_find_copies_of_a_source_path_that_is_a_package(tmp_path: Path) -> None:
    root = _tree(tmp_path / "project", "shop/__init__.py", "shop/core/__init__.py")
    site = _tree(tmp_path / "site-packages", "shop/core/__init__.py")
    copies = find_copies([str(root / "shop/core")], [str(site)], root)
    assert _found(copies, site, root) == {"shop/core": "shop/core"}


def test_find_copies_in_an_environment_inside_the_project(tmp_path: Path) -> None:
    root = _tree(
        tmp_path / "project",
        "shop/__init__.py",
        ".venv/lib/site-packages/shop/__init__.py",
        "vendor/shop/__init__.py",
    )
    site = root / ".venv/lib/site-packages"
    copies = find_copies([str(root)], [str(root), str(root / "vendor"), str(site)], root)
    assert _found(copies, site, root) == {"shop": "shop"}


def test_standard_library_is_not_a_copy(tmp_path: Path) -> None:
    root = _tree(tmp_path / "project", "json/__init__.py")
    assert find_copies([str(root)], [sysconfig.get_path("stdlib")], root) == []


@pytest.mark.skipif(sys.platform == "win32", reason="links need a privilege on Windows")
def test_link_to_the_source_is_not_a_copy(tmp_path: Path) -> None:
    root = _tree(tmp_path / "project", "src/shop/__init__.py")
    site = tmp_path / "site-packages"
    site.mkdir()
    (site / "shop").symlink_to(root / "src/shop")
    assert find_copies([str(root / "src")], [str(site)], root) == []


def test_source_finder_needs_a_whole_name(tmp_path: Path) -> None:
    site, source = tmp_path / "site-packages" / "shop", tmp_path / "src" / "shop"
    finder = SourceFinder([Copy(str(site), str(source))])
    found = finder.find(str(site / "money.py"))
    assert found is not None and Path(found[1]) == source / "money.py"
    assert finder.find(f"{site}_extra") is None


def test_compare(tmp_path: Path) -> None:
    from impacta.baseline import content_sha

    (tmp_path / "a.py").write_bytes(b"installed")
    sha, copies = content_sha(b"installed"), {str(tmp_path): "src/shop"}
    file = "src/shop/a.py"
    same = InstalledCode(copies, {})
    assert compare(same, {file: sha}, {file: sha}) == ([], [])
    assert compare(same, {file: sha}, {file: "edited"}) == ([], [file])
    assert compare(same, {file: "old"}, {file: "edited"}) == ([file], [])
    other = InstalledCode(copies, {file: sha})
    assert compare(other, {file: "source"}, {file: "source"}) == ([], [])
    assert compare(other, {file: "source"}, {file: "edited"}) == ([file], [])
    assert compare(other, {file: sha}, {file: sha}) == ([file], [])  # installed again since
    gone = InstalledCode({str(tmp_path / "gone"): "src/shop"}, {file: sha})
    assert compare(gone, {file: "source"}, {file: "source"}) == ([file], [])
