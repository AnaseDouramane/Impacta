import sqlite3
from pathlib import Path

import pytest

from helpers import GitRepo, copy_sample_project
from impacta.config import load_config
from impacta.coverage import read_coverage_data, run_with_coverage
from impacta.coverage_select import select_by_coverage
from impacta.git import FileLineChanges
from impacta.store import (
    MAP_FILENAME,
    SCHEMA_VERSION,
    CoverageMap,
    CoverageSnapshot,
    StoreError,
    file_sha,
)


def _tables(path: Path) -> set[str]:
    with sqlite3.connect(path) as connection:
        rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        return {row[0] for row in rows}


def test_creates_schema(tmp_path: Path) -> None:
    path = tmp_path / "map.sqlite"
    with CoverageMap(path) as store:
        assert store.get_meta("schema_version") == str(SCHEMA_VERSION)
        assert store.is_empty()
    assert {"meta", "file", "test", "coverage", "import_time"} <= _tables(path)


def test_meta_roundtrip_and_reopen(tmp_path: Path) -> None:
    path = tmp_path / "map.sqlite"
    with CoverageMap(path) as store:
        store.set_meta("commit", "abc")
        store.set_meta("commit", "def")
    with CoverageMap(path) as store:
        assert store.get_meta("commit") == "def"
        assert store.get_meta("missing") is None


def test_open_uses_store_dir(sample_project: Path) -> None:
    config = load_config(sample_project)
    with CoverageMap.open(config) as store:
        assert store.path == config.store_path / MAP_FILENAME
    assert (config.store_path / MAP_FILENAME).is_file()


def test_old_schema_is_rebuilt(tmp_path: Path) -> None:
    path = tmp_path / "map.sqlite"
    with CoverageMap(path) as store:
        store.set_meta("schema_version", "0")
        store.set_meta("commit", "abc")
    with CoverageMap(path) as store:
        assert store.get_meta("schema_version") == str(SCHEMA_VERSION)
        assert store.get_meta("commit") is None


def test_unopenable_path_raises(tmp_path: Path) -> None:
    directory = tmp_path / "map.sqlite"
    directory.mkdir()
    with pytest.raises(StoreError):
        CoverageMap(directory)


@pytest.fixture(scope="module")
def sample_snapshot(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, CoverageSnapshot]:
    """Coverage of the sample project's full suite, recorded once for this module."""
    project = copy_sample_project(tmp_path_factory.mktemp("store") / "sample_project")
    run = run_with_coverage(load_config(project))
    return project, read_coverage_data(run.data_file, project)


def test_results_are_stored_for_every_test(tmp_path: Path) -> None:
    project = copy_sample_project(tmp_path / "sample_project")
    (project / "tests/test_nothing.py").write_text("def test_nothing() -> None:\n    pass\n")
    run = run_with_coverage(load_config(project))
    with CoverageMap(tmp_path / "map.sqlite") as store:
        stats = store.replace_all(read_coverage_data(run.data_file, project), project, run.results)
        results = store.test_results()
    # The new test runs no project code but is still known to the map.
    assert stats.tests == 12
    assert results["tests/test_nothing.py::test_nothing"].outcome == "passed"
    assert results["tests/test_money.py::test_format_price"].duration >= 0


def test_snapshot_groups_lines_by_test(sample_snapshot: tuple[Path, CoverageSnapshot]) -> None:
    _, snapshot = sample_snapshot
    assert len(snapshot.by_test) == 11
    money_test = snapshot.by_test["tests/test_money.py::test_format_price"]
    assert set(money_test) == {"src/shop/money.py", "tests/test_money.py"}
    assert money_test["src/shop/money.py"] == {6}
    # Test code is measured too: the test's own body.
    assert money_test["tests/test_money.py"] == {9}


def test_snapshot_separates_import_time_lines(
    sample_snapshot: tuple[Path, CoverageSnapshot],
) -> None:
    _, snapshot = sample_snapshot
    assert {1, 5} <= snapshot.import_time["src/shop/money.py"]
    assert 2 not in snapshot.import_time["src/shop/money.py"]


def test_snapshot_contains_source_and_test_files_only(
    sample_snapshot: tuple[Path, CoverageSnapshot],
) -> None:
    _, snapshot = sample_snapshot
    assert all(path.startswith(("src/shop/", "tests/")) for path in snapshot.files)
    assert "tests/conftest.py" in snapshot.files or "tests/test_money.py" in snapshot.files


def test_replace_all_stores_everything(
    tmp_path: Path, sample_snapshot: tuple[Path, CoverageSnapshot]
) -> None:
    project, snapshot = sample_snapshot
    with CoverageMap(tmp_path / "map.sqlite") as store:
        stats = store.replace_all(snapshot, project)
        assert stats.tests == 11
        assert stats.files == len(snapshot.files)
        row = store.connection.execute(
            "SELECT sha FROM file WHERE path = ?", ("src/shop/money.py",)
        ).fetchone()
        assert row[0] == file_sha(project / "src/shop/money.py")
        # Replacing again does not duplicate anything.
        assert store.replace_all(snapshot, project) == stats


def test_file_sha_of_missing_file_is_empty(tmp_path: Path) -> None:
    assert file_sha(tmp_path / "missing.py") == ""


def test_stamp_records_commit_and_cleanliness(git_repo: GitRepo, tmp_path: Path) -> None:
    git_repo.write("app.py", "X = 1\n")
    sha = git_repo.commit()
    with CoverageMap(tmp_path / "map.sqlite") as store:
        store.stamp(git_repo.root)
        assert store.commit == sha
        assert store.get_meta("dirty") == "0"
        assert store.get_meta("impacta_version")
        assert store.get_meta("built_at")
        git_repo.write("app.py", "X = 2\n")
        store.stamp(git_repo.root)
        assert store.get_meta("dirty") == "1"


def test_stamp_outside_git_leaves_commit_empty(tmp_path: Path) -> None:
    with CoverageMap(tmp_path / "map.sqlite") as store:
        store.stamp(tmp_path)
        assert store.commit is None


def test_file_hashes(tmp_path: Path, sample_snapshot: tuple[Path, CoverageSnapshot]) -> None:
    project, snapshot = sample_snapshot
    with CoverageMap(tmp_path / "map.sqlite") as store:
        store.replace_all(snapshot, project)
        hashes = store.file_hashes()
    assert set(hashes) == snapshot.files
    assert hashes["src/shop/cart.py"] == file_sha(project / "src/shop/cart.py")


def _build(project: Path, store: CoverageMap) -> None:
    run = run_with_coverage(load_config(project))
    store.replace_all(read_coverage_data(run.data_file, project), project, run.results)


def _partial(project: Path, store: CoverageMap, tests: list[str]) -> None:
    run = run_with_coverage(load_config(project), tests)
    store.update(read_coverage_data(run.data_file, project), project, run.results)


def test_partial_run_replaces_only_its_tests(tmp_path: Path) -> None:
    project = copy_sample_project(tmp_path / "sample_project")
    with CoverageMap(tmp_path / "map.sqlite") as store:
        _build(project, store)
        before = store.stats()
        _partial(project, store, ["tests/test_money.py"])
        assert store.stats() == before
        assert store.stale_files() == set()
        assert set(store.tests_covering("src/shop/money.py", {6})) == {
            "tests/test_money.py::test_format_price",
            "tests/test_checkout.py::test_receipt",
        }


def test_partial_run_on_changed_file_marks_it_stale(tmp_path: Path) -> None:
    project = copy_sample_project(tmp_path / "sample_project")
    with CoverageMap(tmp_path / "map.sqlite") as store:
        _build(project, store)
        money = project / "src/shop/money.py"
        money.write_text("# moved down one line\n" + money.read_text())
        _partial(project, store, ["tests/test_money.py"])
        # test_checkout also covers money.py but did not run again.
        assert store.stale_files() == {"src/shop/money.py"}
        hashes = store.file_hashes()
        assert hashes["src/shop/money.py"] == file_sha(money)


def test_changed_file_is_stale_even_when_all_its_tests_reran(tmp_path: Path) -> None:
    project = copy_sample_project(tmp_path / "sample_project")
    with CoverageMap(tmp_path / "map.sqlite") as store:
        _build(project, store)
        strings = project / "src/shop/utils/strings.py"
        strings.write_text("# shift\n" + strings.read_text())
        _partial(project, store, ["tests"])
        # Line numbers now follow the new content, not the map's commit.
        assert "src/shop/utils/strings.py" in store.stale_files()


def test_new_tests_are_added_by_partial_runs(tmp_path: Path) -> None:
    project = copy_sample_project(tmp_path / "sample_project")
    with CoverageMap(tmp_path / "map.sqlite") as store:
        _build(project, store)
        (project / "tests/test_extra.py").write_text(
            "from shop.money import to_cents\n\n\ndef test_extra() -> None:\n"
            "    assert to_cents(1) == 100\n"
        )
        _partial(project, store, ["tests/test_extra.py"])
        assert "tests/test_extra.py::test_extra" in store.tests_covering("src/shop/money.py", {2})
        assert store.stats().tests == 12


def test_full_build_clears_stale_flags(tmp_path: Path) -> None:
    project = copy_sample_project(tmp_path / "sample_project")
    with CoverageMap(tmp_path / "map.sqlite") as store:
        _build(project, store)
        money = project / "src/shop/money.py"
        money.write_text("# shift\n" + money.read_text())
        _partial(project, store, ["tests/test_money.py"])
        assert store.stale_files()
        _build(project, store)
        assert store.stale_files() == set()


def test_stale_files_fall_back_in_coverage_selection(tmp_path: Path) -> None:
    project = copy_sample_project(tmp_path / "sample_project")
    with CoverageMap(tmp_path / "map.sqlite") as store:
        _build(project, store)
        money = project / "src/shop/money.py"
        money.write_text("# shift\n" + money.read_text())
        _partial(project, store, ["tests/test_money.py"])
        change = FileLineChanges("src/shop/money.py", "src/shop/money.py", {3}, {3})
        selection = select_by_coverage(store, [change])
    assert selection.fallback == {"src/shop/money.py": "coverage of this file is out of date"}


def test_replace_all_records_whether_the_whole_suite_ran(tmp_path: Path) -> None:
    store = CoverageMap(tmp_path / "map.sqlite")
    assert not store.complete
    store.replace_all(CoverageSnapshot({}, {}), tmp_path, complete=True)
    assert store.complete
    store.replace_all(CoverageSnapshot({}, {}), tmp_path)
    assert not store.complete
