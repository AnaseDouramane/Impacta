"""SQLite store for the coverage map: which lines each test executes."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import TracebackType

from coverage.numbits import register_sqlite_functions

from impacta.config import Config
from impacta.log import event, get_logger

logger = get_logger("store")

SCHEMA_VERSION = 1
MAP_FILENAME = "map.sqlite"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- One row per measured source file. sha is the hash of the content the
-- coverage was recorded against.
CREATE TABLE IF NOT EXISTS file (
    id   INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    sha  TEXT NOT NULL
);

-- One row per test, identified by its pytest node id.
CREATE TABLE IF NOT EXISTS test (
    id     INTEGER PRIMARY KEY,
    nodeid TEXT NOT NULL UNIQUE,
    path   TEXT NOT NULL
);

-- Lines a test executes in a file, packed as coverage.py "numbits".
CREATE TABLE IF NOT EXISTS coverage (
    test_id INTEGER NOT NULL REFERENCES test (id) ON DELETE CASCADE,
    file_id INTEGER NOT NULL REFERENCES file (id) ON DELETE CASCADE,
    numbits BLOB NOT NULL,
    PRIMARY KEY (test_id, file_id)
);

-- Lines executed outside any test, mostly module-level code run at import.
CREATE TABLE IF NOT EXISTS import_time (
    file_id INTEGER PRIMARY KEY REFERENCES file (id) ON DELETE CASCADE,
    numbits BLOB NOT NULL
);
"""

_TABLES = ("import_time", "coverage", "test", "file", "meta")


class StoreError(RuntimeError):
    """Raised when the coverage map cannot be read or written."""


class CoverageMap:
    """Read and write the coverage map stored in a SQLite file."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.connection = sqlite3.connect(path)
        except sqlite3.Error as exc:
            raise StoreError(f"cannot open {path}: {exc}") from exc
        self.connection.execute("PRAGMA foreign_keys = ON")
        register_sqlite_functions(self.connection)
        self._ensure_schema()

    @classmethod
    def open(cls, config: Config) -> CoverageMap:
        return cls(config.store_path / MAP_FILENAME)

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> CoverageMap:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def get_meta(self, key: str) -> str | None:
        row = self.connection.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row[0])

    def set_meta(self, key: str, value: str) -> None:
        with self.connection:
            self.connection.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def is_empty(self) -> bool:
        return self.connection.execute("SELECT 1 FROM test LIMIT 1").fetchone() is None

    def clear(self) -> None:
        """Remove all recorded coverage, keeping the schema."""
        with self.connection:
            for table in ("import_time", "coverage", "test", "file"):
                self.connection.execute(f"DELETE FROM {table}")

    def _ensure_schema(self) -> None:
        with self.connection:
            self.connection.executescript(_SCHEMA)
        version = self.get_meta("schema_version")
        if version is None:
            self.set_meta("schema_version", str(SCHEMA_VERSION))
        elif version != str(SCHEMA_VERSION):
            logger.warning(event("coverage map has an old format, rebuilding", found=version))
            with self.connection:
                for table in _TABLES:
                    self.connection.execute(f"DROP TABLE IF EXISTS {table}")
                self.connection.executescript(_SCHEMA)
            self.set_meta("schema_version", str(SCHEMA_VERSION))
