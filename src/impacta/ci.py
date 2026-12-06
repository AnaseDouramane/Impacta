"""Run Impacta inside a CI pipeline."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from impacta.config import Config
from impacta.coverage import CoverageRunError
from impacta.engine import EngineSelection, select
from impacta.git import GitError, run_git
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


PR_EVENTS = {"pull_request", "pull_request_target"}
MODES = ("auto", "selected", "full")


def choose_mode(requested: str, env: Mapping[str, str]) -> str:
    """``auto`` selects tests on pull requests and runs everything elsewhere.

    Merge queues, pushes to a branch, nightly schedules and manual runs get
    the full suite: that is the safety net that catches anything a selection
    missed, and it rebuilds the coverage map for the next pull requests.
    """
    if requested not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    if requested != "auto":
        return requested
    return "selected" if env.get("GITHUB_EVENT_NAME") in PR_EVENTS else "full"


def resolve_base(root: Path, requested: str, env: Mapping[str, str]) -> str:
    """Turn ``auto`` into the right comparison point for this CI event.

    On a pull request it is the merge base with the target branch, so only the
    pull request's own changes count. Elsewhere it is the previous commit.
    """
    if requested != "auto":
        return requested
    target = env.get("GITHUB_BASE_REF")
    if env.get("GITHUB_EVENT_NAME") in PR_EVENTS and target:
        remote = f"origin/{target}"
        _fetch(root, target)
        try:
            return run_git(root, "merge-base", "HEAD", remote).strip()
        except GitError:
            # Shallow history: comparing with the branch tip is a safe superset.
            return remote
    try:
        run_git(root, "rev-parse", "--verify", "--quiet", "HEAD~1")
    except GitError:
        return "HEAD"
    return "HEAD~1"


def _fetch(root: Path, branch: str) -> None:
    """Make sure the target branch, and enough history to reach it, are present."""
    refspec = f"+refs/heads/{branch}:refs/remotes/origin/{branch}"
    try:
        run_git(root, "rev-parse", "--verify", "--quiet", f"origin/{branch}")
    except GitError:
        try:
            run_git(root, "fetch", "--quiet", "--no-tags", "--depth=200", "origin", refspec)
        except GitError:
            return
    try:
        if run_git(root, "rev-parse", "--is-shallow-repository").strip() == "true":
            run_git(root, "fetch", "--quiet", "--no-tags", "--deepen=200", "origin")
    except GitError:
        return


def run_ci(
    config: Config,
    base: str = "auto",
    *,
    mode: str = "auto",
    pytest_args: Sequence[str] = (),
    env: Mapping[str, str] | None = None,
) -> CIResult:
    """Run the affected tests, or the full suite, depending on ``mode`` and the CI event."""
    env = os.environ if env is None else env
    mode = choose_mode(mode, env)
    base = resolve_base(config.root, base, env)
    if mode == "full":
        result = _run_full(config, base, pytest_args, env.get("GITHUB_EVENT_NAME") or "full mode")
    else:
        result = _run(config, base, pytest_args)
    write_outputs(result, env)
    return result


def _run_full(config: Config, base: str, pytest_args: Sequence[str], why: str) -> CIResult:
    selection = EngineSelection(base=base, full_suite_reasons=[f"{why} runs the full suite"])
    try:
        report = run_selection(config, selection, pytest_args=pytest_args)
    except CoverageRunError as exc:
        return CIResult("full", base, selection, RunReport(2, True), [str(exc)])
    return CIResult("full", base, selection, report)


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
