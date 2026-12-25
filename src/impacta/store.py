"""SQLite store for the coverage map: which lines each test executes."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sqlite3
import zlib
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType

from coverage.numbits import numbits_to_nums, nums_to_numbits, register_sqlite_functions

from impacta import __version__, touches
from impacta.baseline import (
    MAX_TEXT_BYTES,
    FileState,
    Manifest,
    content_sha,
    decode,
    diff_many,
    find_renames,
    line_map,
    scan,
)
from impacta.config import Config
from impacta.environment import Environment
from impacta.errors import UserError
from impacta.git import GitError, head_state
from impacta.installed import InstalledCode
from impacta.log import event, get_logger
from impacta.results import TestResult
from impacta.sensitive import is_sensitive

logger = get_logger("store")

SCHEMA_VERSION = 14
MAP_FILENAME = "map.sqlite"
COMPLETE = "complete"  # meta key: the map was built from the whole suite
HISTORY_RUNS = 200

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- One row per measured source file. sha is the hash of the content the
-- coverage was recorded against: every line number stored for the file
-- counts in that version.
CREATE TABLE IF NOT EXISTS file (
    id    INTEGER PRIMARY KEY,
    path  TEXT NOT NULL UNIQUE,
    sha   TEXT NOT NULL
);

-- Every project file as the map last saw it, measured or not. Comparing it
-- with the files on disk tells what changed since, without git.
CREATE TABLE IF NOT EXISTS manifest (
    path     TEXT PRIMARY KEY,
    sha      TEXT NOT NULL,
    size     INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL
);

-- The text of those files, compressed and keyed by content hash, so the
-- lines that changed can be found in the map's own numbering.
CREATE TABLE IF NOT EXISTS blob (
    sha  TEXT PRIMARY KEY,
    data BLOB NOT NULL
);

-- Tests that a change affected but that have not run since: the map has
-- moved past that change, so they are selected until they run and pass.
CREATE TABLE IF NOT EXISTS pending (
    nodeid TEXT PRIMARY KEY,
    reason TEXT NOT NULL
);

-- One row per test, identified by its pytest node id.
CREATE TABLE IF NOT EXISTS test (
    id       INTEGER PRIMARY KEY,
    nodeid   TEXT NOT NULL UNIQUE,
    path     TEXT NOT NULL,
    duration REAL,
    outcome  TEXT
);

-- A set of lines executed in a file, packed as coverage.py "numbits". Tests
-- mostly run the same lines of a file (its imports, a shared fixture), so each
-- distinct set is stored once: on large suites a hundred times less data.
CREATE TABLE IF NOT EXISTS lines (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,  -- never reused: renumbering relies on it
    file_id INTEGER NOT NULL REFERENCES file (id) ON DELETE CASCADE,
    digest  INTEGER NOT NULL,  -- 64-bit hash of numbits, to find a set without indexing it
    numbits BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS lines_by_digest ON lines (file_id, digest);

-- Pairs of tests where the second one's outcome depends on the first running
-- before it (state one leaves behind): selecting either runs both.
CREATE TABLE IF NOT EXISTS coupling (
    first  TEXT NOT NULL,
    second TEXT NOT NULL,
    PRIMARY KEY (first, second)
) WITHOUT ROWID;

-- The lines each test executes in each file. Keyed for selection, which goes
-- from a file to its line sets to their tests; the one index keeps the
-- table small (millions of rows on large suites).
CREATE TABLE IF NOT EXISTS coverage (
    file_id  INTEGER NOT NULL REFERENCES file (id) ON DELETE CASCADE,
    lines_id INTEGER NOT NULL,
    test_id  INTEGER NOT NULL REFERENCES test (id) ON DELETE CASCADE,
    PRIMARY KEY (file_id, lines_id, test_id)
) WITHOUT ROWID;

-- What a test touched in the project while it ran, by kind: files it read,
-- folders it listed, paths it looked for (see impacta.touches). A change to
-- the file, or something added to or removed from the folder or at the path,
-- selects it.
CREATE TABLE IF NOT EXISTS touch (
    path    TEXT NOT NULL,
    kind    TEXT NOT NULL,
    test_id INTEGER NOT NULL REFERENCES test (id) ON DELETE CASCADE,
    PRIMARY KEY (path, kind, test_id)
) WITHOUT ROWID;

-- The same for what a module touched while it was imported: a change there
-- selects the tests that use the module.
CREATE TABLE IF NOT EXISTS import_touch (
    path   TEXT NOT NULL,
    kind   TEXT NOT NULL,
    module TEXT NOT NULL,
    PRIMARY KEY (path, kind, module)
) WITHOUT ROWID;

-- Every test run Impacta records, and the outcome of each test in it.
-- state identifies the exact code that ran: the commit plus any local changes.
CREATE TABLE IF NOT EXISTS run (
    id         INTEGER PRIMARY KEY,
    state      TEXT NOT NULL,
    started_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS result (
    run_id   INTEGER NOT NULL REFERENCES run (id) ON DELETE CASCADE,
    nodeid   TEXT NOT NULL,
    outcome  TEXT NOT NULL,
    duration REAL NOT NULL,
    PRIMARY KEY (run_id, nodeid)
);

CREATE INDEX IF NOT EXISTS result_by_test ON result (nodeid);

-- Answers from the optional language model, keyed by a hash of the request.
CREATE TABLE IF NOT EXISTS llm_cache (
    key           TEXT PRIMARY KEY,
    model         TEXT NOT NULL,
    text          TEXT NOT NULL,
    input_tokens  INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    created_at    TEXT NOT NULL
);

-- Every request made to the model, for cost and latency reports.
CREATE TABLE IF NOT EXISTS llm_call (
    id            INTEGER PRIMARY KEY,
    at            TEXT NOT NULL,
    model         TEXT NOT NULL,
    input_tokens  INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    seconds       REAL NOT NULL,
    cached        INTEGER NOT NULL,
    cost          REAL
);

-- One row per run of selected tests (or the full suite): how much it ran
-- compared with the whole suite, in tests and in seconds.
CREATE TABLE IF NOT EXISTS savings (
    id           INTEGER PRIMARY KEY,
    at           TEXT NOT NULL,
    full_suite   INTEGER NOT NULL,
    ran_tests    INTEGER NOT NULL,
    total_tests  INTEGER NOT NULL,
    ran_seconds  REAL NOT NULL,
    full_seconds REAL NOT NULL
);



-- Lines executed outside any test, mostly module-level code run at import. What
-- importing a test file or another package runs is not here: it counts as
-- coverage of the tests that depend on that import.
CREATE TABLE IF NOT EXISTS import_time (
    file_id INTEGER PRIMARY KEY REFERENCES file (id) ON DELETE CASCADE,
    numbits BLOB NOT NULL
);
"""

_TABLES = (
    "coupling",
    "pending",
    "blob",
    "manifest",
    "savings",
    "llm_call",
    "llm_cache",
    "result",
    "run",
    "import_time",
    "import_touch",
    "touch",
    "coverage",
    "lines",
    "test",
    "file",
    "meta",
)

# Why a test that touched something is selected, by kind (see impacta.touches).
TOUCH_REASONS = {
    touches.READ: "read {} while running",
    touches.LIST: "listed {} while running, where a file came or went",
    touches.SEEN: "looked for {} while running, which came or went",
    touches.TREE: "gave {}, where something changed, to a program",
    touches.CODE: "ran Python code that could not be measured, and the project's code changed",
}


class StoreError(UserError, RuntimeError):
    """Raised when the coverage map cannot be read or written."""


@dataclass(frozen=True)
class MapStats:
    """Size of the coverage map."""

    tests: int
    files: int
    rows: int


# Executed lines: line numbers, or coverage.py numbits (a packed bit set).
Lines = set[int] | bytes


@dataclass
class CoverageSnapshot:
    """Coverage read from one run, with paths relative to the project root.

    Lines are a set of line numbers, or already packed as coverage.py numbits
    (what reading a coverage data file gives, without unpacking millions of
    line numbers on a suite of tens of thousands of tests).
    """

    by_test: dict[str, dict[str, Lines]]
    import_time: dict[str, Lines]
    # Copies of the project's packages the tests ran (pip install without -e),
    # and their sources; and loaded copies that could not be measured.
    installed: dict[str, str] = field(default_factory=dict)
    unmeasured: list[str] = field(default_factory=list)
    # What each module imported in the run touched while it was (impacta.touches).
    import_touched: dict[str, dict[str, set[str]]] = field(default_factory=dict)

    @property
    def files(self) -> set[str]:
        files = set(self.import_time)
        for per_file in self.by_test.values():
            files.update(per_file)
        return files


def _digest(numbits: bytes) -> int:
    """A signed 64-bit hash of a line set, as SQLite stores integers."""
    return int.from_bytes(hashlib.blake2b(numbits, digest_size=8).digest(), "big", signed=True)


def packed(lines: Lines) -> bytes:
    """``lines`` as numbits."""
    return lines if isinstance(lines, bytes) else nums_to_numbits(lines)


def unpacked(lines: Lines) -> set[int]:
    """``lines`` as a set of line numbers."""
    return set(numbits_to_nums(lines)) if isinstance(lines, bytes) else set(lines)


def file_sha(path: Path) -> str:
    """SHA-256 of a file's content, or an empty string if it cannot be read."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def _bit_positions(bits: int) -> set[int]:
    """The positions of the set bits of ``bits``: line numbers, for a numbits mask."""
    positions = set()
    while bits:
        low = bits & -bits
        positions.add(low.bit_length() - 1)
        bits ^= low
    return positions


def _put_aside(path: Path) -> Path:
    """Move a damaged map, and its journal files, out of the way; return where it went."""
    aside = path.with_name(f"{path.name}.damaged")
    for suffix in ("", "-wal", "-shm"):
        part = path.with_name(path.name + suffix)
        if part.exists():
            part.replace(aside.with_name(aside.name + suffix))
    return aside


class CoverageMap:
    """Read and write the coverage map stored in a SQLite file."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.outside: tuple[str, ...] = ()  # folders beyond the root it tracks (monorepos)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.damaged: Path | None = None  # where a damaged map was moved, if it was
        try:
            self._connect()
        except sqlite3.OperationalError as exc:  # cannot open it at all: not a damaged map
            raise StoreError(f"cannot open {path}: {exc}") from exc
        except sqlite3.DatabaseError:
            # A damaged map is put aside, not trusted: the new, empty one makes
            # the next run test everything and record the map again.
            self.damaged = _put_aside(path)
            try:
                self._connect()
            except sqlite3.Error as exc:
                raise StoreError(f"cannot open {path}: {exc}") from exc
        except sqlite3.Error as exc:
            raise StoreError(f"cannot open {path}: {exc}") from exc
        # Each file's coverage, read once while the map does not change (see _file_coverage).
        self._coverage_cache: dict[str, tuple[dict[int, int], dict[int, list[str]]]] = {}
        self._cache_changes = -1

    def _connect(self) -> None:
        # It holds the project's text: for its owner's eyes. SQLite gives its
        # journal files the mode of the database.
        with contextlib.suppress(OSError):  # there already, or a folder it cannot write to
            os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        self.connection = sqlite3.connect(self.path)
        try:
            self.connection.execute("PRAGMA foreign_keys = ON")
            self.connection.execute("PRAGMA journal_mode = WAL")
            self.connection.execute("PRAGMA synchronous = NORMAL")
            register_sqlite_functions(self.connection)
            self._ensure_schema()
        except sqlite3.Error:
            self.connection.close()
            raise

    @classmethod
    def open(cls, config: Config) -> CoverageMap:
        store = cls(config.map_path)
        store.outside = config.outside_paths
        return store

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

    def stats(self) -> MapStats:
        tests, files, rows = (
            self.connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("test", "file", "coverage")
        )
        return MapStats(tests=tests, files=files, rows=rows)

    def replace_all(
        self,
        snapshot: CoverageSnapshot,
        root: Path,
        results: Mapping[str, TestResult] | None = None,
        *,
        complete: bool = False,
    ) -> MapStats:
        """Replace the whole map with the coverage and results of a full run.

        Tests that ran but executed no project code still get a row, so the
        map knows they exist. ``complete`` says the run collected the whole
        suite, so a source file missing from the map was never imported by it.
        """
        self.set_meta(COMPLETE, "1" if complete else "0")
        results = results or {}
        with self.connection:
            for table in (
                "pending",
                "import_time",
                "import_touch",
                "touch",
                "coverage",
                "lines",
                "test",
                "file",
            ):
                self.connection.execute(f"DELETE FROM {table}")
            self.connection.executemany(
                "INSERT INTO file (path, sha) VALUES (?, ?)",
                ((path, file_sha(root / path)) for path in sorted(snapshot.files)),
            )
            file_ids = self._ids("file", "path")
            self.connection.executemany(
                "INSERT INTO test (nodeid, path, duration, outcome) VALUES (?, ?, ?, ?)",
                (
                    _test_row(nodeid, results.get(nodeid))
                    for nodeid in sorted(set(snapshot.by_test) | set(results))
                ),
            )
            test_ids = self._ids("test", "nodeid")
            self._insert_coverage(snapshot, test_ids, file_ids)
            self._insert_touches(results, test_ids)
            self._insert_import_touches(snapshot)
            self._insert_import_time(snapshot, file_ids)
        return self.stats()

    def stamp(self, root: Path, manifest: Manifest | None = None) -> None:
        """Record the files, commit and time the map was built against.

        ``manifest`` is the project as it was when the run started; without
        it, the project is scanned now.
        """
        if manifest is None:
            manifest = scan(root, skip=self.skip_dirs(root), outside=self.outside)
        self.set_manifest(manifest, root)
        self.stamp_commit(root)

    def stamp_commit(self, root: Path) -> None:
        """Record the commit (if any) and the time of the map's latest update."""
        try:
            commit, dirty = head_state(root)
        except GitError:
            commit, dirty = "", False
        self.set_meta("commit", commit)
        self.set_meta("dirty", "1" if dirty else "0")
        self.set_meta("built_at", datetime.now(UTC).isoformat(timespec="seconds"))
        self.set_meta("impacta_version", __version__)

    def skip_dirs(self, root: Path) -> tuple[str, ...]:
        """The store's own directory, relative to ``root``, which scans leave out."""
        try:
            return (self.path.parent.resolve().relative_to(root.resolve()).as_posix(),)
        except ValueError:
            return ()

    def scan(self, root: Path, previous: Manifest | None = None) -> Manifest:
        """The project's files now, reusing the hashes of files that look untouched."""
        known = self.manifest() if previous is None else previous
        return scan(
            root, known, skip=self.skip_dirs(root), outside=self.outside, extra=self.extra_files()
        )

    def extra_files(self) -> list[str]:
        """Files git ignores that the tests depend on all the same: tracked with the others."""
        try:
            return [str(path) for path in json.loads(self.get_meta("extra_files") or "[]")]
        except (ValueError, TypeError):
            return []

    def set_extra_files(self, paths: Iterable[str]) -> None:
        self.set_meta("extra_files", json.dumps(sorted(paths)))

    @property
    def commit(self) -> str | None:
        """The commit the map was built against, if known."""
        return self.get_meta("commit") or None

    def file_hashes(self) -> dict[str, str]:
        """Content hash of every file, as it was when its coverage was recorded."""
        rows = self.connection.execute("SELECT path, sha FROM file ORDER BY path")
        return {str(path): str(sha) for path, sha in rows}

    def advance(
        self,
        snapshot: CoverageSnapshot,
        root: Path,
        results: Mapping[str, TestResult],
        manifest: Manifest,
        *,
        removed_tests: Collection[str] = (),
    ) -> MapStats:
        """Move the map forward to ``manifest`` after a run of some of the tests.

        The tests that ran replace their coverage with what they ran now.
        Every other test keeps its coverage, renumbered through a diff of each
        file that changed: an unchanged line keeps its test, wherever it
        moved. Tests that ran a changed line lose that line here; the caller
        makes sure each of them either ran or is pending.
        """
        ran = set(snapshot.by_test) | set(results)
        self._follow_renames(root, manifest)
        with self.connection:
            files = {
                str(path): (int(file_id), str(sha))
                for file_id, path, sha in self.connection.execute("SELECT id, path, sha FROM file")
            }
            ran_ids = {
                int(row[0])
                for row in self.connection.execute("SELECT id, nodeid FROM test")
                if str(row[1]) in ran
            }
            changed: list[tuple[str, int, str]] = []
            for path, (file_id, sha) in files.items():
                state = manifest.get(path)
                if state is not None and state.sha == sha:
                    continue
                if state is None and not (root / path).is_file():
                    self.connection.execute("DELETE FROM file WHERE id = ?", (file_id,))
                    continue
                new_sha = state.sha if state is not None else file_sha(root / path)
                if new_sha != sha:
                    changed.append((path, file_id, new_sha))
            texts = [
                (self.baseline_text(path), _text_with_sha(root / path, sha))
                for path, _, sha in changed
            ]
            both = [i for i, (old, new) in enumerate(texts) if old is not None and new]
            diffs = dict(
                zip(
                    both,
                    diff_many([(texts[i][0] or "", texts[i][1] or "") for i in both]),
                    strict=True,
                )
            )
            for index, (path, file_id, new_sha) in enumerate(changed):
                old_text, new_text = texts[index]
                mapping = (
                    line_map(path, old_text, new_text, diffs[index])
                    if index in diffs and old_text is not None and new_text
                    else {}
                )
                self._renumber(path, file_id, new_sha, mapping, ran_ids, set(snapshot.import_time))
            test_ids = {nodeid: self._upsert_test(nodeid, results.get(nodeid)) for nodeid in ran}
            # One pass over the table: coverage is not indexed by test.
            self.connection.execute(
                "DELETE FROM coverage WHERE test_id IN (SELECT value FROM json_each(?))",
                (json.dumps(sorted(test_ids.values())),),
            )
            file_ids = {path: self._file_id(path, root, manifest) for path in snapshot.files}
            self._insert_coverage(snapshot, test_ids, file_ids)
            self.connection.execute(
                "DELETE FROM touch WHERE test_id IN (SELECT value FROM json_each(?))",
                (json.dumps(sorted(test_ids.values())),),
            )
            self._insert_touches(results, test_ids)
            self._insert_import_touches(snapshot)
            self._insert_import_time(snapshot, file_ids)
            self.connection.executemany(
                "DELETE FROM test WHERE nodeid = ?",
                ((nodeid,) for nodeid in removed_tests if nodeid not in ran),
            )
            # Line sets no test runs any more.
            self.connection.execute(
                "DELETE FROM lines WHERE NOT EXISTS (SELECT 1 FROM coverage "
                "WHERE coverage.file_id = lines.file_id AND coverage.lines_id = lines.id)"
            )
        self.set_manifest(manifest, root)
        return self.stats()

    def _follow_renames(self, root: Path, manifest: Manifest) -> None:
        """Move the coverage of files that moved to their new path, keeping their old text."""

        def read_new(path: str) -> str | None:
            try:
                return decode((root / path).read_bytes())
            except OSError:
                return None

        renames = find_renames(self.manifest(), manifest, self.baseline_text, read_new)
        if not renames:
            return
        with self.connection:
            for new_path, old_path in renames.items():
                exists = self.connection.execute(
                    "SELECT 1 FROM file WHERE path = ?", (new_path,)
                ).fetchone()
                if exists:
                    continue
                self.connection.execute(
                    "UPDATE file SET path = ? WHERE path = ?", (new_path, old_path)
                )
                # The old text stays reachable under the new path for renumbering.
                self.connection.execute(
                    "INSERT OR REPLACE INTO manifest (path, sha, size, mtime_ns) "
                    "SELECT ?, sha, size, mtime_ns FROM manifest WHERE path = ?",
                    (new_path, old_path),
                )

    def _renumber(
        self,
        path: str,
        file_id: int,
        new_sha: str,
        mapping: Mapping[int, int],
        keep_tests: set[int],
        keep_import_time: set[str],
    ) -> None:
        """Carry a changed file's coverage over to its new version, through ``mapping``."""
        # Tests in keep_tests are renumbered too; the caller then replaces
        # their coverage with what they ran now.
        old = self.connection.execute(
            "SELECT id, numbits FROM lines WHERE file_id = ?", (file_id,)
        ).fetchall()
        self.connection.execute("DELETE FROM lines WHERE file_id = ?", (file_id,))
        renumbered: dict[bytes, int] = {}
        moves: list[tuple[int, int, int]] = []
        gone: list[tuple[int]] = []
        for old_id, numbits in old:
            lines = {mapping[n] for n in numbits_to_nums(numbits) if n in mapping}
            if not lines:
                gone.append((int(old_id),))
                continue
            new = nums_to_numbits(lines)
            if new not in renumbered:
                # Ids are never reused, so a new id is no old one: no move applies twice.
                renumbered[new] = self._lines_id(file_id, new)
            moves.append((renumbered[new], file_id, int(old_id)))
        self.connection.executemany(
            "DELETE FROM coverage WHERE file_id = ? AND lines_id = ?",
            ((file_id, old_id) for (old_id,) in gone),
        )
        # Two old sets can renumber to the same new one; a test has one set per file.
        self.connection.executemany(
            "UPDATE OR IGNORE coverage SET lines_id = ? WHERE file_id = ? AND lines_id = ?", moves
        )
        if path not in keep_import_time:
            row = self.connection.execute(
                "SELECT numbits FROM import_time WHERE file_id = ?", (file_id,)
            ).fetchone()
            if row is not None:
                self._store_lines("import_time", None, None, file_id, row[0], mapping)
        self.connection.execute("UPDATE file SET sha = ? WHERE id = ?", (new_sha, file_id))

    def _insert_import_time(self, snapshot: CoverageSnapshot, file_ids: Mapping[str, int]) -> None:
        self.connection.executemany(
            # Empty: the file was imported, and its lines not seen this time.
            "INSERT INTO import_time (file_id, numbits) VALUES (?, ?) ON CONFLICT (file_id) "
            "DO UPDATE SET numbits = excluded.numbits WHERE length(excluded.numbits) > 0",
            ((file_ids[path], packed(lines)) for path, lines in snapshot.import_time.items()),
        )

    def _insert_coverage(
        self,
        snapshot: CoverageSnapshot,
        test_ids: Mapping[str, int],
        file_ids: Mapping[str, int],
    ) -> None:
        """Insert what each test in ``snapshot`` ran, storing each line set once."""
        known: dict[tuple[int, bytes], int] = {}

        def lines_id(file_id: int, numbits: bytes) -> int:
            key = (file_id, numbits)
            found = known.get(key)
            if found is None:
                found = known[key] = self._lines_id(file_id, numbits)
            return found

        self.connection.executemany(
            "INSERT OR IGNORE INTO coverage (file_id, lines_id, test_id) VALUES (?, ?, ?)",
            (
                (file_ids[path], lines_id(file_ids[path], packed(lines)), test_ids[nodeid])
                for nodeid, per_file in snapshot.by_test.items()
                for path, lines in per_file.items()
            ),
        )

    def _lines_id(self, file_id: int, numbits: bytes) -> int:
        """The id of this line set of a file, stored now if it is new."""
        digest = _digest(numbits)
        for found, stored in self.connection.execute(
            "SELECT id, numbits FROM lines WHERE file_id = ? AND digest = ?", (file_id, digest)
        ):
            if stored == numbits:
                return int(found)
        cursor = self.connection.execute(
            "INSERT INTO lines (file_id, digest, numbits) VALUES (?, ?, ?)",
            (file_id, digest, numbits),
        )
        return int(cursor.lastrowid or 0)

    def _store_lines(
        self,
        table: str,
        key: str | None,
        key_value: int | None,
        file_id: int,
        numbits: bytes,
        mapping: Mapping[int, int],
    ) -> None:
        lines = {mapping[n] for n in numbits_to_nums(numbits) if n in mapping}
        where = "file_id = ?" + (f" AND {key} = ?" if key else "")
        args: tuple[object, ...] = (file_id, key_value) if key else (file_id,)
        if lines:
            self.connection.execute(
                f"UPDATE {table} SET numbits = ? WHERE {where}", (nums_to_numbits(lines), *args)
            )
        else:
            self.connection.execute(f"DELETE FROM {table} WHERE {where}", args)

    def _file_id(self, path: str, root: Path, manifest: Manifest) -> int:
        state = manifest.get(path)
        sha = state.sha if state is not None else file_sha(root / path)
        row = self.connection.execute(
            "INSERT INTO file (path, sha) VALUES (?, ?) "
            "ON CONFLICT (path) DO UPDATE SET sha = excluded.sha RETURNING id",
            (path, sha),
        ).fetchone()
        return int(row[0])

    # --- the project as the map saw it -----------------------------------------

    def manifest(self) -> Manifest:
        """Every project file as it was when the map was last brought up to date."""
        rows = self.connection.execute("SELECT path, sha, size, mtime_ns FROM manifest")
        return {str(p): FileState(str(sha), int(size), int(mtime)) for p, sha, size, mtime in rows}

    @property
    def has_baseline(self) -> bool:
        return self.connection.execute("SELECT 1 FROM manifest LIMIT 1").fetchone() is not None

    def set_manifest(self, manifest: Manifest, root: Path) -> None:
        """Record ``manifest`` as the map's view of the project, with each file's text.

        A file read now whose content no longer matches the manifest keeps no
        text: its every line then counts as changed, which is the safe side.
        Nor does one that holds secrets by its name, or that git ignores: it is
        not meant to leave this folder, and the map does (the cache of a CI).
        """
        private = {path for path in manifest if is_sensitive(path)} | set(self.extra_files())
        known = {str(row[0]) for row in self.connection.execute("SELECT sha FROM blob")}
        blobs: dict[str, bytes] = {}
        for path, state in manifest.items():
            if state.sha in known or state.sha in blobs or state.size > MAX_TEXT_BYTES:
                continue
            if path in private:
                continue
            try:
                data = (root / path).read_bytes()
            except OSError:
                continue
            if content_sha(data) == state.sha and decode(data) is not None:
                blobs[state.sha] = zlib.compress(data, 6)
        with self.connection:
            self.connection.execute("DELETE FROM manifest")
            self.connection.executemany(
                "INSERT INTO manifest (path, sha, size, mtime_ns) VALUES (?, ?, ?, ?)",
                ((p, s.sha, s.size, s.mtime_ns) for p, s in sorted(manifest.items())),
            )
            self.connection.executemany(
                "INSERT OR IGNORE INTO blob (sha, data) VALUES (?, ?)", blobs.items()
            )
            kept = {state.sha for path, state in manifest.items() if path not in private}
            self.connection.executemany(
                "DELETE FROM blob WHERE sha = ?", ((sha,) for sha in sorted(known - kept))
            )

    def baseline_text(self, path: str) -> str | None:
        """The text of ``path`` as the map saw it, if it existed and was text."""
        row = self.connection.execute(
            "SELECT blob.data FROM manifest JOIN blob ON blob.sha = manifest.sha "
            "WHERE manifest.path = ?",
            (path,),
        ).fetchone()
        if row is None:
            return None
        return decode(zlib.decompress(row[0]))

    # --- tests owed a run ------------------------------------------------------

    def pending(self) -> dict[str, str]:
        """Tests to select until they run and pass, with why."""
        rows = self.connection.execute("SELECT nodeid, reason FROM pending ORDER BY nodeid")
        return {str(nodeid): str(reason) for nodeid, reason in rows}

    def set_pending(self, pending: Mapping[str, str]) -> None:
        with self.connection:
            self.connection.execute("DELETE FROM pending")
            self.connection.executemany(
                "INSERT INTO pending (nodeid, reason) VALUES (?, ?)", sorted(pending.items())
            )

    # --- the Python environment ------------------------------------------------

    def environment(self) -> Environment | None:
        """The interpreter and packages the map's tests ran with, if recorded."""
        raw = self.get_meta("environment")
        if not raw:
            return None
        try:
            value = json.loads(raw)
        except ValueError:
            return None
        return Environment.from_meta(value) if isinstance(value, dict) else None

    def set_environment(self, environment: Environment) -> None:
        self.set_meta("environment", json.dumps(environment.to_meta(), sort_keys=True))

    def installed_code(self) -> InstalledCode | None:
        """The installed copies of the project the map's tests ran, if any."""
        try:
            raw = json.loads(self.get_meta("installed") or "{}")
            copies = {str(k): str(v) for k, v in raw["copies"].items()}
            other = {str(k): str(v) for k, v in raw["differing"].items()}
        except (ValueError, KeyError, AttributeError):
            return None
        return InstalledCode(copies, other) if copies else None

    def set_installed_code(self, code: InstalledCode) -> None:
        self.set_meta("installed", json.dumps(code.to_meta(), sort_keys=True))

    def _insert_touches(
        self, results: Mapping[str, TestResult], test_ids: Mapping[str, int]
    ) -> None:
        self.connection.executemany(
            "INSERT OR IGNORE INTO touch (path, kind, test_id) VALUES (?, ?, ?)",
            (
                (path, kind, test_ids[nodeid])
                for nodeid, result in results.items()
                if nodeid in test_ids
                for kind, paths in result.touched.items()
                for path in paths
            ),
        )

    def _insert_import_touches(self, snapshot: CoverageSnapshot) -> None:
        modules = snapshot.import_touched
        self.connection.executemany(
            "DELETE FROM import_touch WHERE module = ?", ((module,) for module in modules)
        )
        self.connection.executemany(
            "INSERT INTO import_touch (path, kind, module) VALUES (?, ?, ?)",
            (
                (path, kind, module)
                for module, touched in modules.items()
                for kind, paths in touched.items()
                for path in paths
            ),
        )

    def tests_touching(self, touched: Mapping[str, Iterable[str]]) -> dict[str, list[str]]:
        """Tests that touched one of the paths, given by kind, while they ran, and why."""
        found: dict[str, list[str]] = {}
        for kind, paths in touched.items():
            rows = self.connection.execute(
                "SELECT touch.path, test.nodeid FROM touch JOIN test ON test.id = touch.test_id "
                "WHERE touch.kind = ? AND touch.path IN (SELECT value FROM json_each(?))",
                (kind, json.dumps(sorted(paths))),
            )
            for path, nodeid in rows:
                found.setdefault(str(nodeid), []).append(TOUCH_REASONS[kind].format(path))
        return found

    def files_read(self) -> list[str]:
        """Every file some test was seen reading."""
        rows = self.connection.execute(
            "SELECT DISTINCT path FROM touch WHERE kind = ?", (touches.READ,)
        )
        return sorted(str(path) for (path,) in rows)

    def tests_reading(self, path: str) -> list[str]:
        """The tests seen reading a file."""
        return sorted(self.tests_touching({touches.READ: [path]}))

    def modules_touching(self, touched: Mapping[str, Iterable[str]]) -> dict[str, set[str]]:
        """Modules that touched one of the paths, given by kind, on import, and which."""
        found: dict[str, set[str]] = {}
        for kind, paths in touched.items():
            rows = self.connection.execute(
                "SELECT module, path FROM import_touch "
                "WHERE kind = ? AND path IN (SELECT value FROM json_each(?))",
                (kind, json.dumps(sorted(paths))),
            )
            for module, path in rows:
                found.setdefault(str(module), set()).add(str(path))
        return found

    def _ids(self, table: str, key: str) -> dict[str, int]:
        rows = self.connection.execute(f"SELECT {key}, id FROM {table}")
        return {str(name): int(row_id) for name, row_id in rows}

    def _upsert_test(self, nodeid: str, result: TestResult | None) -> int:
        row = self.connection.execute(
            "INSERT INTO test (nodeid, path, duration, outcome) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (nodeid) DO UPDATE SET "
            "duration = COALESCE(excluded.duration, duration), "
            "outcome = COALESCE(excluded.outcome, outcome) "
            "RETURNING id",
            _test_row(nodeid, result),
        ).fetchone()
        return int(row[0])

    def test_results(self) -> dict[str, TestResult]:
        """Last known outcome and duration of every test that has one."""
        rows = self.connection.execute(
            "SELECT nodeid, outcome, duration FROM test WHERE outcome IS NOT NULL ORDER BY nodeid"
        )
        return {
            str(nodeid): TestResult(outcome=str(outcome), duration=float(duration or 0.0))
            for nodeid, outcome, duration in rows
        }

    def files_run_by(self, nodeids: Iterable[str]) -> dict[str, set[str]]:
        """The files each of ``nodeids`` ran, as the map knows them."""
        files: dict[str, set[str]] = {}
        rows = self.connection.execute(
            "SELECT test.nodeid, file.path FROM coverage "
            "JOIN test ON test.id = coverage.test_id JOIN file ON file.id = coverage.file_id "
            "WHERE test.nodeid IN (SELECT value FROM json_each(?))",
            (json.dumps(sorted(nodeids)),),
        )
        for nodeid, path in rows:
            files.setdefault(str(nodeid), set()).add(str(path))
        return files

    def add_coupling(self, first: str, second: str) -> None:
        """Remember that ``second`` behaves differently unless ``first`` runs before it."""
        with self.connection:
            self.connection.execute(
                "INSERT OR IGNORE INTO coupling (first, second) VALUES (?, ?)", (first, second)
            )

    def couplings(self) -> list[tuple[str, str]]:
        return [
            (str(first), str(second))
            for first, second in self.connection.execute(
                "SELECT first, second FROM coupling ORDER BY first, second"
            )
        ]

    def record_run(self, state: str, results: Mapping[str, TestResult]) -> int:
        """Keep the outcome of every test in a run, for flakiness detection."""
        with self.connection:
            cursor = self.connection.execute(
                "INSERT INTO run (state, started_at) VALUES (?, ?)",
                (state, datetime.now(UTC).isoformat(timespec="seconds")),
            )
            run_id = int(cursor.lastrowid or 0)
            self.connection.executemany(
                "INSERT INTO result (run_id, nodeid, outcome, duration) VALUES (?, ?, ?, ?)",
                (
                    (run_id, nodeid, result.outcome, result.duration)
                    for nodeid, result in results.items()
                ),
            )
            # Keep the history bounded.
            self.connection.execute(
                "DELETE FROM run WHERE id NOT IN (SELECT id FROM run ORDER BY id DESC LIMIT ?)",
                (HISTORY_RUNS,),
            )
        return run_id

    def flaky_tests(self) -> set[str]:
        """Tests that both passed and failed on exactly the same code."""
        rows = self.connection.execute(
            "SELECT result.nodeid FROM result JOIN run ON run.id = result.run_id "
            "WHERE result.outcome IN ('passed', 'failed') "
            "GROUP BY result.nodeid, run.state HAVING COUNT(DISTINCT result.outcome) > 1"
        )
        return {str(row[0]) for row in rows}

    @property
    def complete(self) -> bool:
        """Whether the map comes from a run of the whole suite."""
        return self.get_meta(COMPLETE) == "1"

    def test_ids(self) -> list[str]:
        """Every test the map has recorded."""
        return [str(row[0]) for row in self.connection.execute("SELECT nodeid FROM test")]

    def tests_in_file(self, path: str) -> list[str]:
        """Tests collected from ``path`` itself: in a source file, its doctests."""
        prefix = f"{path}::"
        rows = self.connection.execute(
            "SELECT nodeid FROM test WHERE substr(nodeid, 1, ?) = ?", (len(prefix), prefix)
        )
        return [str(row[0]) for row in rows]

    def has_file(self, path: str) -> bool:
        row = self.connection.execute("SELECT 1 FROM file WHERE path = ?", (path,)).fetchone()
        return row is not None

    def tests_covering(self, path: str, lines: set[int]) -> dict[str, set[int]]:
        """Tests that execute any of ``lines`` in ``path``, with the lines each one runs."""
        if not lines:
            return {}
        masks, tests = self._file_coverage(path)
        wanted = 0
        for line in lines:
            if line >= 0:
                wanted |= 1 << line
        found: dict[str, set[int]] = {}
        for lines_id, mask in masks.items():
            common = mask & wanted
            if not common:
                continue
            hit = _bit_positions(common)
            for nodeid in tests.get(lines_id, ()):
                found[nodeid] = set(hit)
        return found

    def line_sets(
        self, path: str, among: Collection[str] | None = None
    ) -> list[tuple[int, list[str]]]:
        """Each set of lines of ``path`` that tests ran, as bits, with those tests.

        Only the tests ``among`` some, when given: on a large suite, asking for
        a few of them takes far less than reading what every test ran.
        """
        if among is not None:
            found: dict[bytes, list[str]] = {}
            for numbits, nodeid in self.connection.execute(
                "SELECT lines.numbits, test.nodeid FROM coverage "
                "JOIN lines ON lines.id = coverage.lines_id "
                "JOIN test ON test.id = coverage.test_id "
                "WHERE coverage.file_id = (SELECT id FROM file WHERE path = ?) "
                "AND coverage.test_id IN ("
                "SELECT id FROM test WHERE nodeid IN (SELECT value FROM json_each(?)))",
                (path, json.dumps(list(among))),
            ):
                found.setdefault(bytes(numbits), []).append(str(nodeid))
            return [(int.from_bytes(lines, "little"), tests) for lines, tests in found.items()]
        masks, tests = self._file_coverage(path)
        return [(mask, tests.get(lines_id, [])) for lines_id, mask in masks.items()]

    def line_counts(self, path: str) -> list[tuple[int, int]]:
        """Each set of lines of ``path`` that tests ran, as bits, with how many tests did."""
        rows = self.connection.execute(
            "SELECT lines.numbits, ran.tests FROM lines JOIN ("
            "SELECT lines_id, COUNT(*) AS tests FROM coverage "
            "WHERE file_id = (SELECT id FROM file WHERE path = ?) GROUP BY lines_id"
            ") AS ran ON ran.lines_id = lines.id",
            (path,),
        )
        return [(int.from_bytes(bytes(numbits), "little"), int(tests)) for numbits, tests in rows]

    def _file_coverage(self, path: str) -> tuple[dict[int, int], dict[int, list[str]]]:
        """The distinct line sets recorded for ``path``, as integer bit sets, and their tests.

        Selection asks about the same files many times; reading each once, while
        the map is unchanged, saves a query and an unpacking per question.
        """
        if self._cache_changes != self.connection.total_changes:
            self._coverage_cache.clear()
            self._cache_changes = self.connection.total_changes
        cached = self._coverage_cache.get(path)
        if cached is not None:
            return cached
        row = self.connection.execute("SELECT id FROM file WHERE path = ?", (path,)).fetchone()
        masks: dict[int, int] = {}
        tests: dict[int, list[str]] = {}
        if row is not None:
            file_id = int(row[0])
            for lines_id, numbits in self.connection.execute(
                "SELECT id, numbits FROM lines WHERE file_id = ?", (file_id,)
            ):
                masks[int(lines_id)] = int.from_bytes(bytes(numbits), "little")
            for nodeid, lines_id in self.connection.execute(
                "SELECT test.nodeid, coverage.lines_id FROM coverage "
                "JOIN test ON test.id = coverage.test_id WHERE coverage.file_id = ?",
                (file_id,),
            ):
                tests.setdefault(int(lines_id), []).append(str(nodeid))
        self._coverage_cache[path] = (masks, tests)
        return masks, tests

    def import_time_lines(self, path: str) -> set[int]:
        """Lines of ``path`` that run when it is imported, outside any test."""
        row = self.connection.execute(
            "SELECT import_time.numbits FROM import_time "
            "JOIN file ON file.id = import_time.file_id WHERE file.path = ?",
            (path,),
        ).fetchone()
        return set(numbits_to_nums(row[0])) if row else set()

    def clear(self) -> None:
        """Remove all recorded coverage, keeping the schema."""
        with self.connection:
            for table in (
                "pending",
                "manifest",
                "blob",
                "import_time",
                "coverage",
                "lines",
                "test",
                "file",
            ):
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


def _text_with_sha(path: Path, sha: str) -> str | None:
    """The file's text, if it still has the content ``sha`` names."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    return decode(data) if content_sha(data) == sha else None


def _test_row(nodeid: str, result: TestResult | None) -> tuple[str, str, float | None, str | None]:
    return (
        nodeid,
        nodeid.split("::", 1)[0],
        result.duration if result else None,
        result.outcome if result else None,
    )
