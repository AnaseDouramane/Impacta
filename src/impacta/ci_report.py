"""Markdown for pull request comments and job summaries."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from impacta.ci import CIResult
from impacta.config import Config
from impacta.store import MAP_FILENAME, CoverageMap

COMMENT_MARKER = "<!-- impacta -->"
MAX_LISTED = 30


@dataclass(frozen=True)
class Savings:
    """How a run compares with running the whole suite, from known durations."""

    total_tests: int
    full_seconds: float
    ran_tests: int
    ran_seconds: float

    @property
    def saved_seconds(self) -> float:
        return max(0.0, self.full_seconds - self.ran_seconds)


def estimate_savings(config: Config, result: CIResult) -> Savings | None:
    """Compare the run with the full suite, using the durations in the coverage map."""
    if result.report is None and result.selection is None:
        return None
    if not (config.store_path / MAP_FILENAME).is_file():
        return None
    with CoverageMap.open(config) as store:
        results = store.test_results()
    if not results:
        return None
    full_seconds = sum(r.duration for r in results.values())
    ran = result.report.ran if result.report else 0
    ran_seconds = result.report.seconds if result.report else 0.0
    return Savings(len(results), full_seconds, ran, ran_seconds)


def render_comment(config: Config, result: CIResult) -> str:
    """A pull request comment: what ran, what was skipped, and why."""
    lines = [COMMENT_MARKER, "### Impacta", ""]
    lines += _headline(config, result)
    selection = result.selection
    if result.mode == "selected" and selection and selection.tests:
        lines += ["", "<details><summary>Why these tests</summary>", ""]
        for test in selection.tests[:MAX_LISTED]:
            lines.append(f"- `{test.path}`: {'; '.join(test.reasons)}")
        if len(selection.tests) > MAX_LISTED:
            lines.append(f"- ... and {len(selection.tests) - MAX_LISTED} more")
        lines += ["", "</details>"]
    if selection and selection.untraced_changes:
        lines += [
            "",
            "Not traced, no test selected for them: "
            + ", ".join(f"`{path}`" for path in selection.untraced_changes),
        ]
    if result.misses:
        lines += [
            "",
            f"**Selection check:** {len(result.misses)} failing test(s) would not have been "
            "selected: " + ", ".join(f"`{n}`" for n in result.misses),
        ]
    for note in result.notes:
        if not note.startswith("selection would have missed"):
            lines += ["", f"_{note}_"]
    return "\n".join(lines) + "\n"


def _headline(config: Config, result: CIResult) -> list[str]:
    report = result.report
    base = (result.base or "")[:12]
    if report is None:
        return [f"No tests affected by the changes since `{base}`."]
    verdict = "all passed" if not report.failed else f"**{report.failed} failed**"
    if result.mode == "full":
        reasons = result.selection.full_suite_reasons if result.selection else []
        why = f" ({'; '.join(reasons)})" if reasons else ""
        head = [f"Ran the **full suite**{why}: {report.ran} tests, {verdict}."]
    else:
        changed = len(result.selection.changed_files) if result.selection else 0
        head = [
            f"Ran **{report.ran} test(s)** affected by {changed} changed file(s) since "
            f"`{base}`: {verdict}."
        ]
    savings = estimate_savings(config, result)
    if savings and result.mode == "selected":
        share = report.ran / savings.total_tests if savings.total_tests else 0
        head += [
            "",
            "| | |",
            "| --- | ---: |",
            f"| Tests run | {report.ran} of {savings.total_tests} ({share:.0%}) |",
            f"| Test time | {savings.ran_seconds:.1f}s of {savings.full_seconds:.1f}s |",
            f"| Time saved | {savings.saved_seconds:.1f}s |",
        ]
    return head


def render_summary(config: Config, result: CIResult) -> str:
    """The job summary shown on the workflow run page: the comment, plus failures."""
    body = render_comment(config, result).replace(COMMENT_MARKER + "\n", "", 1)
    report = result.report
    if report and report.failures:
        body += "\n#### Failures\n"
        for failure in report.failures[:MAX_LISTED]:
            body += f"\n`{failure['nodeid']}`\n\n```\n{failure['message']}\n```\n"
    return body


def write_step_summary(config: Config, result: CIResult, path: str | None) -> None:
    """Append to ``$GITHUB_STEP_SUMMARY`` when running in GitHub Actions."""
    if not path:
        return
    with Path(path).open("a", encoding="utf-8") as handle:
        handle.write(render_summary(config, result))
