"""Keep score of the time selection saves, run after run."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from statistics import median

from impacta.store import CoverageMap


@dataclass(frozen=True)
class SavingsSummary:
    runs: int
    selected_runs: int
    tests_run: int
    tests_skipped: int
    seconds_run: float
    seconds_saved: float
    median_share: float  # share of the suite run, median over selected runs

    @property
    def share_saved(self) -> float:
        total = self.seconds_run + self.seconds_saved
        return self.seconds_saved / total if total else 0.0


def record_savings(
    store: CoverageMap, *, full_suite: bool, ran_tests: int, ran_seconds: float
) -> None:
    """Log one run against the size of the whole suite, as the map knows it."""
    known = store.test_results()
    total_tests = max(len(known), ran_tests)
    full_seconds = max(sum(r.duration for r in known.values()), ran_seconds)
    with store.connection:
        store.connection.execute(
            "INSERT INTO savings "
            "(at, full_suite, ran_tests, total_tests, ran_seconds, full_seconds) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                datetime.now(UTC).isoformat(timespec="seconds"),
                int(full_suite),
                ran_tests,
                total_tests,
                ran_seconds,
                full_seconds,
            ),
        )


def summarize_savings(store: CoverageMap) -> SavingsSummary:
    rows = store.connection.execute(
        "SELECT full_suite, ran_tests, total_tests, ran_seconds, full_seconds FROM savings"
    ).fetchall()
    selected = [row for row in rows if not row[0]]
    shares = [row[1] / row[2] for row in selected if row[2]]
    return SavingsSummary(
        runs=len(rows),
        selected_runs=len(selected),
        tests_run=sum(row[1] for row in rows),
        tests_skipped=sum(max(0, row[2] - row[1]) for row in selected),
        seconds_run=sum(row[3] for row in rows),
        seconds_saved=sum(max(0.0, row[4] - row[3]) for row in selected),
        median_share=median(shares) if shares else 1.0,
    )
