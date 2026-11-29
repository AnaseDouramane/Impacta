"""Turn per-mutant outcomes into the numbers the benchmark reports."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from statistics import mean, median
from typing import Any


@dataclass(frozen=True)
class StrategySummary:
    """How one strategy did across every mutant the full suite kills."""

    strategy: str
    mutants: int
    caught: int
    safety: float  # share of killable mutants the selection still catches
    mean_selection_ratio: float  # share of tests run, averaged per mutant
    median_selection_ratio: float
    mean_time_ratio: float  # share of suite time spent, averaged per mutant
    full_suite_rate: float

    @property
    def missed(self) -> int:
        return self.mutants - self.caught


def summarize(records: Iterable[dict[str, Any]]) -> list[StrategySummary]:
    """Aggregate records (one per mutant) by strategy.

    Only mutants that the full suite kills count: a selection cannot be
    blamed for missing a bug no test detects.
    """
    by_strategy: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        if record.get("status") != "killed":
            continue
        for outcome in record["selections"]:
            by_strategy.setdefault(outcome["strategy"], []).append(outcome)
    summaries = []
    for strategy, outcomes in by_strategy.items():
        ratios = [o["selected_tests"] / o["total_tests"] for o in outcomes if o["total_tests"]]
        times = [o["selected_seconds"] / o["total_seconds"] for o in outcomes if o["total_seconds"]]
        caught = sum(1 for o in outcomes if o["caught"])
        summaries.append(
            StrategySummary(
                strategy=strategy,
                mutants=len(outcomes),
                caught=caught,
                safety=caught / len(outcomes),
                mean_selection_ratio=mean(ratios) if ratios else 0.0,
                median_selection_ratio=median(ratios) if ratios else 0.0,
                mean_time_ratio=mean(times) if times else 0.0,
                full_suite_rate=sum(1 for o in outcomes if o["full_suite"]) / len(outcomes),
            )
        )
    return sorted(summaries, key=lambda s: s.strategy)
