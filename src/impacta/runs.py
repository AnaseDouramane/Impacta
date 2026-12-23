"""Run a selection and fold the results back into the coverage map."""

from __future__ import annotations

import json
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from impacta.config import Config
from impacta.engine import EngineSelection
from impacta.languages import language_for
from impacta.recording import NO_MAP, finish_run, start_run
from impacta.results import CoverageRun

_NO_TESTS = 5  # pytest's exit code when it collected nothing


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
    map_note: str = ""  # why the map was not updated, if it was not

    @property
    def ran(self) -> int:
        return self.passed + self.failed + self.skipped

    @property
    def verdict(self) -> str:
        """How the run ended, in a few words: no failed test is not yet a pass."""
        if self.failed:
            return f"{self.failed} failed"
        if self.exit_code == _NO_TESTS:
            return "no test was collected"
        if self.exit_code:
            return f"the run did not complete (exit code {self.exit_code})"
        return "all passed" if self.ran else "no test ran"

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


def settle(selection: EngineSelection) -> bool:
    """Decide what a selection runs, and say whether that is anything.

    Without a usable map it is the whole suite, once, which builds the map:
    imports alone cannot show that no test is affected.
    """
    if selection.without_map and not selection.needs_full_suite:
        selection.full_suite_reasons = [f"{NO_MAP}: running everything once to build it"]
    return selection.needs_full_suite or bool(selection.tests)


def run_selection(
    config: Config,
    selection: EngineSelection,
    *,
    python: str | None = None,
    pytest_args: Sequence[str] = (),
    timeout: float | None = None,
    cancel: threading.Event | None = None,
    exactly: bool = False,
) -> RunReport:
    """Run the selected tests (or the full suite) and fold their coverage into the map.

    A run of the whole suite rebuilds the map; a partial run moves it forward
    (see ``impacta.recording``). Without a map yet, the whole suite runs once
    to build it, unless ``exactly`` the selected tests are wanted (one of
    several parallel jobs). Either way the outcomes go into the run history used for
    ordering and flaky detection.
    """
    start = start_run(config, selection)
    if start.reasons == [NO_MAP] and not exactly:
        selection.strategy = "static"  # a git base can answer where the map cannot
        settle(selection)
    language = language_for(config)
    tests = [] if selection.needs_full_suite else selection.nodeids
    result = language.run_with_coverage(
        config, tests, runner=python, args=pytest_args, timeout=timeout, cancel=cancel
    )
    collection = result.collection
    whole = (
        selection.needs_full_suite
        and language.runs_whole_suite(pytest_args)
        and (collection is None or all(item in result.results for item in collection.items))
    )
    recorded = finish_run(
        config,
        start,
        result.results,
        language.read_coverage(result, config),
        collection=collection,
        whole_suite=whole,
        runner=python,
    )
    report = summarize_run(result, selection.needs_full_suite)
    if recorded.action == "kept":
        report.map_note = f"the map was not updated ({recorded.detail})"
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
    # Selected tests that are gone leave nothing to run: a pass. A whole suite
    # without a test is a mistake (a wrong folder, a renamed file), as in pytest.
    nothing_left = result.returncode == _NO_TESTS and not full_suite
    return RunReport(
        exit_code=0 if nothing_left else result.returncode,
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
