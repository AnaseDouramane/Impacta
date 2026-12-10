"""Run a selection and fold the results back into the coverage map."""

from __future__ import annotations

import json
import sys
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from impacta.config import Config
from impacta.engine import EngineSelection
from impacta.git import code_state
from impacta.languages import language_for
from impacta.results import CoverageRun
from impacta.savings import record_savings
from impacta.store import CoverageMap


@dataclass
class RunReport:
    """What happened when the selected tests ran."""

    exit_code: int
    full_suite: bool
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    seconds: float = 0.0
    failures: list[dict[str, str]] = field(default_factory=list)  # node id and message
    output: str = ""

    @property
    def ran(self) -> int:
        return self.passed + self.failed + self.skipped

    def to_dict(self) -> dict[str, Any]:
        return {
            "exit_code": self.exit_code,
            "full_suite": self.full_suite,
            "ran": self.ran,
            "passed": self.passed,
            "failed": self.failed,
            "skipped": self.skipped,
            "seconds": round(self.seconds, 3),
            "failures": self.failures,
        }


def run_selection(
    config: Config,
    selection: EngineSelection,
    *,
    python: str = sys.executable,
    pytest_args: Sequence[str] = (),
    timeout: float | None = None,
    cancel: threading.Event | None = None,
) -> RunReport:
    """Run the selected tests (or the full suite) and update the map with their coverage.

    A full run replaces the map; a partial run updates it. Either way the
    outcomes go into the run history used for ordering and flaky detection.
    """
    tests = [] if selection.needs_full_suite else selection.nodeids
    result = language_for(config).run_with_coverage(
        config, tests, runner=python, args=pytest_args, timeout=timeout, cancel=cancel
    )
    _record(config, selection, result, pytest_args)
    report = summarize_run(result, selection.needs_full_suite)
    save_last_run(config, selection, report)
    return report


LAST_RUN_FILE = "last-run.json"


def save_last_run(config: Config, selection: EngineSelection, report: RunReport) -> None:
    """Keep the latest run's results where tools (and agents) can read them later."""
    payload = {
        "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "base": selection.base,
        "strategy": selection.strategy,
        "changed_files": selection.changed_files,
        "selected": selection.nodeids,
        **report.to_dict(),
    }
    config.store_path.mkdir(parents=True, exist_ok=True)
    (config.store_path / LAST_RUN_FILE).write_text(json.dumps(payload, indent=2), encoding="utf-8")


def load_last_run(config: Config) -> dict[str, Any] | None:
    try:
        data: dict[str, Any] = json.loads(
            (config.store_path / LAST_RUN_FILE).read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return None
    return data


def summarize_run(result: CoverageRun, full_suite: bool) -> RunReport:
    outcomes = result.results.values()
    return RunReport(
        exit_code=0 if result.returncode in (0, 5) else result.returncode,
        full_suite=full_suite,
        passed=sum(r.outcome == "passed" for r in outcomes),
        failed=sum(r.outcome == "failed" for r in outcomes),
        skipped=sum(r.outcome == "skipped" for r in outcomes),
        seconds=sum(r.duration for r in outcomes),
        failures=[
            {"nodeid": nodeid, "message": r.message}
            for nodeid, r in sorted(result.results.items())
            if r.outcome == "failed"
        ],
        output=result.output,
    )


def _record(
    config: Config,
    selection: EngineSelection,
    result: CoverageRun,
    pytest_args: Sequence[str] = (),
) -> None:
    language = language_for(config)
    snapshot = language.read_coverage(result, config)
    with CoverageMap.open(config) as store:
        if selection.needs_full_suite:
            store.replace_all(
                snapshot,
                config.root,
                result.results,
                complete=language.runs_whole_suite(pytest_args),
            )
            store.stamp(config.root)
        else:
            store.update(snapshot, config.root, result.results)
        store.record_run(code_state(config.root), result.results)
        outcomes = result.results.values()
        record_savings(
            store,
            full_suite=selection.needs_full_suite,
            ran_tests=len(result.results),
            ran_seconds=sum(r.duration for r in outcomes),
        )
