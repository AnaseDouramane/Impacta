"""Fit a selection into a time budget, keeping the riskiest tests."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from statistics import median

from impacta.coverage import TestResult
from impacta.ordering import FAILED, UNKNOWN, summarize
from impacta.select import SelectedTest

ALWAYS_RUN = "always run (configured)"


@dataclass
class BudgetResult:
    """The tests that fit the budget and those left out."""

    kept: list[SelectedTest] = field(default_factory=list)
    dropped: list[SelectedTest] = field(default_factory=list)
    estimated_seconds: float = 0.0


def risk(test: SelectedTest, results: Mapping[str, TestResult], flaky: Collection[str]) -> float:
    """Higher means more likely to catch a problem with this change.

    Recent failures and tests never run come first. Line-level evidence
    (the test runs a changed line) weighs more than file-level evidence
    (the test imports a changed module). Flaky tests weigh less, since a
    failure from them says little.
    """
    group, _ = summarize(test.path, results)
    score = {FAILED: 100.0, UNKNOWN: 50.0}.get(group, 0.0)
    for reason in test.reasons:
        if reason.startswith("runs "):
            score += 10
        elif reason.startswith("depends on ") or reason == "test file changed":
            score += 5
        else:
            score += 2
    if test.path in flaky:
        score -= 20
    return score


def apply_budget(
    tests: Sequence[SelectedTest],
    results: Mapping[str, TestResult],
    budget_seconds: float,
    flaky: Collection[str] = (),
) -> BudgetResult:
    """Keep the riskiest tests whose estimated durations add up to at most the budget.

    Tests configured as always-run are always kept. Tests with no recorded
    duration are estimated at the median known duration.
    """
    known = [result.duration for result in results.values()]
    default = median(known) if known else 1.0

    def duration(test: SelectedTest) -> float:
        group, seconds = summarize(test.path, results)
        return default if group == UNKNOWN else seconds

    outcome = BudgetResult()
    pinned = [test for test in tests if ALWAYS_RUN in test.reasons]
    for test in pinned:  # reserved first: their time is spent whatever happens
        outcome.kept.append(test)
        outcome.estimated_seconds += duration(test)
    others = [test for test in tests if ALWAYS_RUN not in test.reasons]
    ranked = sorted(others, key=lambda t: (-risk(t, results, flaky), duration(t), t.path))
    for test in ranked:
        cost = duration(test)
        if outcome.estimated_seconds + cost <= budget_seconds:
            outcome.kept.append(test)
            outcome.estimated_seconds += cost
        else:
            outcome.dropped.append(test)
    order = {test.path: index for index, test in enumerate(tests)}
    outcome.kept.sort(key=lambda t: order[t.path])
    return outcome
