"""Run Impacta inside a CI pipeline."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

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


def run_ci(
    config: Config,
    base: str,
    *,
    pytest_args: Sequence[str] = (),
    env: Mapping[str, str] | None = None,
) -> CIResult:
    """Run the tests affected by changes since ``base``."""
    env = os.environ if env is None else env
    selection = select(config, base=base)
    if not selection.needs_full_suite and not selection.tests:
        return CIResult("selected", base, selection, None, [f"no tests affected since {base}"])
    try:
        report = run_selection(config, selection, pytest_args=pytest_args)
    except CoverageRunError as exc:
        return CIResult("selected", base, selection, RunReport(2, False), [str(exc)])
    mode = "full" if selection.needs_full_suite else "selected"
    return CIResult(mode, base, selection, report)
