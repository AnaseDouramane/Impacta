"""Tests whose outcome depends on another test that runs before them.

A test that leaves state behind (a module global, a cache, a row, an
environment variable) can make a later test pass or fail. Run alone, or in a
subset that leaves the first one out, the later test then behaves differently:
a failure nobody can explain, or worse, a failure the subset hides.

Impacta cannot see shared state in coverage, so it finds these pairs the way
a person would: a test that fails (or passes) after the tests before it but
not on its own is run again with halves of those tests until the one it
depends on is left. The pair is kept in the map, and from then on selecting
either test runs both, in their usual order.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from impacta.config import Config
from impacta.coverage_plugin import ENV_RUN_ONLY

# What a run of a few tests says about the one under study.
Outcome = str  # "passed", "failed" or "missing"


@dataclass
class OrderReport:
    """What checking one test found."""

    test: str
    alone: Outcome
    after_others: Outcome
    depends_on: str | None = None
    runs: int = 0

    @property
    def order_dependent(self) -> bool:
        return self.alone != self.after_others

    def describe(self) -> str:
        if self.alone == "missing":
            return f"{self.test}: pytest did not collect it"
        if not self.order_dependent:
            return (
                f"{self.test}: {self.alone} alone and after the tests before it: "
                "it does not depend on their order (flaky, or failing for another reason)"
            )
        if self.depends_on is None:
            return (
                f"{self.test}: {self.alone} alone but {self.after_others} after the tests "
                "before it, and no single one of them explains it"
            )
        return (
            f"{self.test}: {self.alone} alone but {self.after_others} after "
            f"{self.depends_on}; they now always run together"
        )


Runner = Callable[[Sequence[str]], dict[str, Outcome]]


def check_order(test: str, before: Sequence[str], run: Runner, max_runs: int = 40) -> OrderReport:
    """Find which test of ``before`` (in run order) changes the outcome of ``test``.

    Assumes one test is responsible, as is usual: halving keeps the half that
    still reproduces the outcome seen after all of them.
    """
    runs = 1
    alone = run([test]).get(test, "missing")
    report = OrderReport(test=test, alone=alone, after_others=alone, runs=runs)
    if alone == "missing" or not before:
        return report
    runs += 1
    after = run([*before, test]).get(test, "missing")
    report.after_others = after
    report.runs = runs
    if after == alone or after == "missing":
        return report
    candidates = list(before)
    while len(candidates) > 1 and runs < max_runs:
        half = candidates[: len(candidates) // 2]
        runs += 1
        if run([*half, test]).get(test, "missing") == after:
            candidates = half
        else:
            candidates = candidates[len(candidates) // 2 :]
    if len(candidates) == 1:
        runs += 1
        if run([candidates[0], test]).get(test, "missing") == after:
            report.depends_on = candidates[0]
    report.runs = runs
    return report


def runner_for(config: Config, python: str | None = None) -> Runner:
    """Run exactly the given tests, in the order given, and report each one's outcome."""

    def run(tests: Sequence[str]) -> dict[str, Outcome]:
        with tempfile.TemporaryDirectory(prefix="impacta-order-") as tmp:
            only = Path(tmp) / "only.json"
            only.write_text(json.dumps(list(tests)), encoding="utf-8")
            report = Path(tmp) / "report.json"
            env = {
                key: value
                for key, value in os.environ.items()
                if not key.startswith("IMPACTA_") and key != "COVERAGE_PROCESS_START"
            }
            env[ENV_RUN_ONLY] = str(only)
            env[ENV_ORDER_REPORT] = str(report)
            files = list(dict.fromkeys(test.split("::", 1)[0] for test in tests))
            subprocess.run(
                [
                    python or sys.executable,
                    "-m",
                    "pytest",
                    "-q",
                    "-p",
                    "no:randomly",
                    "-p",
                    "no:cacheprovider",
                    "-p",
                    "impacta.order",
                    "-p",
                    "impacta.coverage_plugin",
                    *files,
                ],
                cwd=config.root,
                env=env,
                capture_output=True,
                check=False,
            )
            try:
                return dict(json.loads(report.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                return {}

    return run


# Set in the pytest runs above: where this module, as a pytest plugin, writes outcomes.
ENV_ORDER_REPORT = "IMPACTA_ORDER_REPORT"
_ORDER: list[str] = []
_OUTCOMES: dict[str, Outcome] = {}


def pytest_collection_modifyitems(session: object, config: object, items: list[object]) -> None:
    """Run the tests in the order asked for, not the order of their files."""
    path = os.environ.get(ENV_ORDER_REPORT)
    only = os.environ.get(ENV_RUN_ONLY)
    if not path or not only:
        return
    from impacta.coverage_plugin import project_nodeid

    wanted = json.loads(Path(only).read_text(encoding="utf-8"))
    position = {nodeid: index for index, nodeid in enumerate(wanted)}
    items.sort(key=lambda item: position.get(project_nodeid(item.nodeid), len(position)))  # type: ignore[attr-defined]


def pytest_runtest_logreport(report: object) -> None:
    if not os.environ.get(ENV_ORDER_REPORT):
        return
    from impacta.coverage_plugin import project_nodeid

    nodeid = project_nodeid(report.nodeid)  # type: ignore[attr-defined]
    if report.failed:  # type: ignore[attr-defined]
        _OUTCOMES[nodeid] = "failed"
    elif report.skipped and nodeid not in _OUTCOMES:  # type: ignore[attr-defined]
        _OUTCOMES[nodeid] = "skipped"
    elif report.when == "call" and nodeid not in _OUTCOMES:  # type: ignore[attr-defined]
        _OUTCOMES[nodeid] = "passed"


def pytest_sessionfinish(session: object, exitstatus: int) -> None:
    path = os.environ.get(ENV_ORDER_REPORT)
    if path:
        Path(path).write_text(json.dumps(_OUTCOMES), encoding="utf-8")


def collection_order(config: Config, python: str | None = None) -> list[str]:
    """Every test, in the order pytest runs them."""
    from impacta.coverage_plugin import project_nodeid

    result = subprocess.run(
        [python or sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:randomly"],
        cwd=config.root,
        capture_output=True,
        text=True,
        check=False,
    )
    return [
        project_nodeid(line.strip())
        for line in result.stdout.splitlines()
        if "::" in line and not line.startswith((" ", "="))
    ]
