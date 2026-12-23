"""Run Impacta inside a CI pipeline."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from impacta.config import Config
from impacta.engine import EngineSelection, select
from impacta.git import GitError, check_ref, run_git
from impacta.languages import language_for
from impacta.results import CoverageRunError
from impacta.runs import RunReport, run_selection
from impacta.select import SelectedTest
from impacta.sharding import shard
from impacta.status import map_status
from impacta.store import CoverageMap


@dataclass
class CIResult:
    """What a CI run decided and what happened."""

    mode: str  # "selected" or "full"
    base: str | None
    selection: EngineSelection | None
    report: RunReport | None
    notes: list[str] = field(default_factory=list)
    would_select: EngineSelection | None = None  # full runs: what a selected run would pick
    misses: list[str] = field(default_factory=list)  # failures that selection would skip
    sharded: bool = False

    @property
    def checked(self) -> bool:
        """A full run compared its failures with what a selection would have picked."""
        return self.mode == "full" and self.would_select is not None

    @property
    def exit_code(self) -> int:
        return self.report.exit_code if self.report else 0

    @property
    def map_rebuilt(self) -> bool:
        """A full run replaces the map; that is the version worth caching."""
        return (
            self.mode == "full"
            and not self.sharded
            and self.report is not None
            and self.report.ran > 0
            and not self.report.map_note
        )

    def outputs(self) -> dict[str, str]:
        report = self.report
        return {
            "mode": self.mode,
            "selected": str(len(self.selection.tests) if self.selection else 0),
            "ran": str(report.ran if report else 0),
            "failed": str(report.failed if report else 0),
            "map-rebuilt": "true" if self.map_rebuilt else "false",
            # Empty when nothing was checked: "0" would claim a check that never ran.
            "misses": str(len(self.misses)) if self.checked else "",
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
MISSES_FILE = "misses.json"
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
    shard_index: int = 1,
    shards: int = 1,
) -> CIResult:
    """Run the affected tests, or the full suite, depending on ``mode`` and the CI event.

    With ``shards`` > 1, this job runs only its share (``shard_index``, 1-based).
    """
    env = os.environ if env is None else env
    if not 1 <= shard_index <= shards:
        raise ValueError(f"shard {shard_index} of {shards} does not exist")
    mode = choose_mode(mode, env)
    base = check_ref(resolve_base(config.root, base, env))
    if shards > 1:
        result = _run_shard(config, base, mode, pytest_args, shard_index, shards)
    elif mode == "full":
        result = _run_full(config, base, pytest_args, env.get("GITHUB_EVENT_NAME") or "full mode")
    else:
        result = _run(config, base, pytest_args)
    if result.report is not None and result.report.map_note:
        result.notes.append(result.report.map_note)
    elif result.selection is not None and result.selection.warning:
        result.notes.append(result.selection.warning)
    write_outputs(result, env)
    return result


def _run_shard(
    config: Config, base: str, mode: str, pytest_args: Sequence[str], index: int, total: int
) -> CIResult:
    """Run one shard. A sharded run updates the map but never replaces it."""
    files = [str(p) for p in language_for(config).test_files(config.root, config.test_paths)]
    if mode != "full" and not _has_usable_map(config):
        mode = "full"  # without a map, a selection could pass having checked nothing
    if mode == "full":
        selection = EngineSelection(
            base=base, tests=[SelectedTest(f, ("full suite, sharded",)) for f in files]
        )
        notes = ["sharded full runs do not refresh the cached map; keep one unsharded full job"]
    else:
        selection = select(config, base=base, runner=sys.executable)
        notes = []
        if selection.needs_full_suite:
            reasons = tuple(selection.full_suite_reasons)
            selection.tests = [SelectedTest(f, reasons) for f in files]
            selection.full_suite_reasons = []
            mode = "full"
    with CoverageMap.open(config) as store:
        results = store.test_results()
    mine = set(shard(selection.nodeids, results, index, total))
    selection.tests = [test for test in selection.tests if test.path in mine]
    notes.append(f"shard {index} of {total}: {len(selection.tests)} test(s)")
    if not selection.tests:
        return CIResult(mode, base, selection, None, notes)
    try:
        report = run_selection(config, selection, pytest_args=pytest_args, exactly=True)
    except CoverageRunError as exc:
        return CIResult(mode, base, selection, RunReport(2, mode == "full"), [*notes, str(exc)])
    result = CIResult(mode, base, selection, report, notes)
    result.sharded = True
    return result


def _run_full(config: Config, base: str, pytest_args: Sequence[str], why: str) -> CIResult:
    # Before running everything, ask what a selected run would have picked, so
    # the full run can check that selection against reality.
    would_select = (
        select(config, base=base, runner=sys.executable) if _has_usable_map(config) else None
    )
    selection = EngineSelection(base=base, full_suite_reasons=[f"{why} runs the full suite"])
    try:
        report = run_selection(config, selection, pytest_args=pytest_args)
    except CoverageRunError as exc:
        return CIResult("full", base, selection, RunReport(2, True), [str(exc)])
    result = CIResult("full", base, selection, report, would_select=would_select)
    if would_select is None:
        result.notes.append("no usable coverage map before this run; selection not checked")
    else:
        result.misses = find_misses(would_select, [f["nodeid"] for f in report.failures])
        save_misses(config, result)
        if result.misses:
            result.notes.append(
                f"selection would have missed {len(result.misses)} failing test(s): "
                + ", ".join(result.misses)
            )
    return result


def find_misses(would_select: EngineSelection, failures: Sequence[str]) -> list[str]:
    """Failing tests a selected run would not have run."""
    if would_select.needs_full_suite:
        return []
    chosen = set(would_select.nodeids)
    return [
        nodeid
        for nodeid in failures
        if not ({nodeid, nodeid.split("::", 1)[0], nodeid.split("[", 1)[0]} & chosen)
    ]


def save_misses(config: Config, result: CIResult) -> None:
    """Keep the misses next to the map, for reports and for improving selection."""
    payload = {
        "base": result.base,
        "selected": result.would_select.nodeids if result.would_select else [],
        "misses": result.misses,
    }
    config.store_path.mkdir(parents=True, exist_ok=True)
    (config.store_path / MISSES_FILE).write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _has_usable_map(config: Config) -> bool:
    if not config.map_path.is_file():
        return False
    try:
        with CoverageMap.open(config) as store:
            return map_status(store, config.root).usable
    except sqlite3.DatabaseError:
        return False  # a damaged map is no map: the full run rebuilds it


def _run(config: Config, base: str, pytest_args: Sequence[str]) -> CIResult:
    if not _has_usable_map(config):
        # Without a map only the import graph speaks, and it cannot see dynamic
        # imports, data files or plugins: an empty answer would be a pass that
        # checked nothing. Run everything, which also builds the map.
        return _run_full(config, base, pytest_args, "without a usable coverage map, CI")
    selection = select(config, base=base, runner=sys.executable)
    if not selection.needs_full_suite and not selection.tests:
        return CIResult("selected", base, selection, None, [f"no tests affected since {base}"])
    try:
        report = run_selection(config, selection, pytest_args=pytest_args)
    except CoverageRunError as exc:
        return CIResult("selected", base, selection, RunReport(2, False), [str(exc)])
    mode = "full" if selection.needs_full_suite else "selected"
    return CIResult(mode, base, selection, report)
