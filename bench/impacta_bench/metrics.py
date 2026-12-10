"""Turn per-mutant outcomes into the numbers the benchmark reports."""

from __future__ import annotations

import math
import random
from collections.abc import Iterable
from dataclasses import dataclass
from statistics import mean, median
from typing import Any

Z95 = 1.959964  # two-sided 95% normal quantile
BOOTSTRAP_SAMPLES = 2000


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
    # 95% intervals: Wilson for the share missed, a bootstrap over commits for the
    # mean share of tests run (bugs on one commit share a map and are not independent).
    miss_rate_ci: tuple[float, float] = (0.0, 0.0)
    mean_selection_ci: tuple[float, float] = (0.0, 0.0)
    # Testing time until the first failing test, as a share of the full suite's
    # time, over the bugs the strategy caught.
    median_first_failure_ratio: float | None = None
    errors: int = 0  # bugs for which the strategy could not select at all

    @property
    def missed(self) -> int:
        return self.mutants - self.caught


def summarize(records: Iterable[dict[str, Any]]) -> list[StrategySummary]:
    """Aggregate records (one per mutant) by strategy.

    Only mutants that the full suite kills count: a selection cannot be
    blamed for missing a bug no test detects.
    """
    by_strategy: dict[str, list[dict[str, Any]]] = {}
    clusters: dict[str, list[str]] = {}
    for record in records:
        if record.get("status") != "killed":
            continue
        cluster = f"{record.get('repo', '')}@{record.get('commit', '')}"
        for outcome in record["selections"]:
            by_strategy.setdefault(outcome["strategy"], []).append(outcome)
            clusters.setdefault(outcome["strategy"], []).append(cluster)
    summaries = []
    for strategy, outcomes in by_strategy.items():
        ratios = [o["selected_tests"] / o["total_tests"] for o in outcomes if o["total_tests"]]
        times = [o["selected_seconds"] / o["total_seconds"] for o in outcomes if o["total_seconds"]]
        caught = sum(1 for o in outcomes if o["caught"])
        first = [
            o["first_failure_seconds"] / o["total_seconds"]
            for o in outcomes
            if o.get("first_failure_seconds") is not None and o["total_seconds"]
        ]
        grouped: dict[str, list[float]] = {}
        for outcome, cluster in zip(outcomes, clusters[strategy], strict=True):
            if outcome["total_tests"]:
                grouped.setdefault(cluster, []).append(
                    outcome["selected_tests"] / outcome["total_tests"]
                )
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
                miss_rate_ci=wilson(len(outcomes) - caught, len(outcomes)),
                mean_selection_ci=cluster_bootstrap(list(grouped.values()), seed=strategy),
                median_first_failure_ratio=median(first) if first else None,
                errors=sum(1 for o in outcomes if o.get("error")),
            )
        )
    return sorted(summaries, key=lambda s: s.strategy)


def wilson(successes: int, trials: int, z: float = Z95) -> tuple[float, float]:
    """Wilson score interval for a proportion; sound even at 0 or ``trials`` successes."""
    if trials == 0:
        return (0.0, 1.0)
    p = successes / trials
    denominator = 1 + z * z / trials
    centre = (p + z * z / (2 * trials)) / denominator
    margin = z * math.sqrt(p * (1 - p) / trials + z * z / (4 * trials * trials)) / denominator
    return (max(0.0, centre - margin), min(1.0, centre + margin))


def cluster_bootstrap(
    clusters: list[list[float]], samples: int = BOOTSTRAP_SAMPLES, seed: str = ""
) -> tuple[float, float]:
    """95% percentile interval of the mean, resampling whole clusters.

    Values in one cluster (bugs on the same commit) move together, so they
    are drawn together; resampling single values would make the interval
    look narrower than the data allow.
    """
    if not clusters:
        return (0.0, 0.0)
    rng = random.Random(seed)
    means = []
    for _ in range(samples):
        drawn = [value for _ in clusters for value in rng.choice(clusters)]
        means.append(mean(drawn))
    means.sort()
    return (means[int(0.025 * samples)], means[int(0.975 * samples) - 1])
