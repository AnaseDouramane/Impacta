import sqlite3
from pathlib import Path

import pytest

from impacta.config import load_config
from impacta.store import MAP_FILENAME, SCHEMA_VERSION, CoverageMap, StoreError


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
