"""The map must stay fast on suites with thousands of tests."""

import time
from pathlib import Path

from impacta.store import CoverageMap, CoverageSnapshot

TESTS = 3000
FILES = 40


def _synthetic_snapshot() -> CoverageSnapshot:
    by_test = {
        f"tests/test_{n % 50}.py::test_{n}": {
            f"src/pkg/mod_{(n + k) % FILES}.py": set(range(1 + n % 7, 60, 3)) for k in range(4)
        }
        for n in range(TESTS)
    }
    import_time = {f"src/pkg/mod_{f}.py": {1, 2, 3} for f in range(FILES)}
    return CoverageSnapshot(by_test=by_test, import_time=import_time)


def test_large_map_ingest_and_query(tmp_path: Path) -> None:
    snapshot = _synthetic_snapshot()
    with CoverageMap(tmp_path / "map.sqlite") as store:
        start = time.perf_counter()
        stats = store.replace_all(snapshot, tmp_path)
        ingest = time.perf_counter() - start
        assert stats.tests == TESTS
        assert stats.rows == TESTS * 4

        start = time.perf_counter()
        for f in range(FILES):
            store.tests_covering(f"src/pkg/mod_{f}.py", {10, 11})
        query = time.perf_counter() - start
    # Generous limits: these only catch accidental quadratic behaviour.
    assert ingest < 10
    assert query < 5


def test_lookup_by_file_uses_the_index(tmp_path: Path) -> None:
    with CoverageMap(tmp_path / "map.sqlite") as store:
        plan = store.connection.execute(
            "EXPLAIN QUERY PLAN SELECT test_id FROM coverage WHERE file_id = 1"
        ).fetchall()
    assert any("coverage_by_file" in str(row) for row in plan)
