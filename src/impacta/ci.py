"""Run Impacta inside a CI pipeline."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from impacta.config import Config
from impacta.coverage import CoverageRunError
from impacta.engine import EngineSelection, select
from impacta.runs import RunReport, run_selection


@dataclass
class CIResult:
    """What a CI run decided and what happened."""

    mode: str  # "selected" or "full"
    base: str | None
    selection: EngineSelection | None
    report: RunReport | None
    notes: list[str] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        return self.report.exit_code if self.report else 0

    @property
    def map_rebuilt(self) -> bool:
        """A full run replaces the map; that is the version worth caching."""
        return self.mode == "full" and self.report is not None and self.report.ran > 0

    def outputs(self) -> dict[str, str]:
        report = self.report
        return {
            "mode": self.mode,
            "selected": str(len(self.selection.tests) if self.selection else 0),
            "ran": str(report.ran if report else 0),
            "failed": str(report.failed if report else 0),
            "map-rebuilt": "true" if self.map_rebuilt else "false",
        }


def write_outputs(result: CIResult, env: Mapping[str, str]) -> None:
    """Expose results as step outputs when running in GitHub Actions."""
    path = env.get("GITHUB_OUTPUT")
    if not path:
        return
    with Path(path).open("a", encoding="utf-8") as handle:
        for key, value in result.outputs().items():
            handle.write(f"{key}={value}\n")


def run_ci(
    config: Config,
    base: str,
    *,
    pytest_args: Sequence[str] = (),
    env: Mapping[str, str] | None = None,
) -> CIResult:
    """Run the tests affected by changes since ``base``."""
    env = os.environ if env is None else env
    result = _run(config, base, pytest_args)
    write_outputs(result, env)
    return result


def _run(config: Config, base: str, pytest_args: Sequence[str]) -> CIResult:
    selection = select(config, base=base)
    if not selection.needs_full_suite and not selection.tests:
        return CIResult("selected", base, selection, None, [f"no tests affected since {base}"])
    try:
        report = run_selection(config, selection, pytest_args=pytest_args)
    except CoverageRunError as exc:
        return CIResult("selected", base, selection, RunReport(2, False), [str(exc)])
    mode = "full" if selection.needs_full_suite else "selected"
    return CIResult(mode, base, selection, report)
