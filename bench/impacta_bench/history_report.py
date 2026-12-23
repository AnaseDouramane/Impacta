"""Summarize the history benchmark (``chain`` results) and the scale test into Markdown."""

from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Any


def _records(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _pct(value: float) -> str:
    return f"{100 * value:.1f}%"


def repo_summary(path: Path) -> dict[str, Any]:
    records = _records(path)
    updates = [r for r in records if r["type"] == "update"]
    mutants = [r for r in records if r["type"] == "mutant" and r.get("status") == "killed"]
    full = sum(u["full"]["seconds"] for u in updates)
    impacta = sum(u["impacta"]["select_seconds"] + u["impacta"]["run_seconds"] for u in updates)
    testmon_ok = [u for u in updates if u["testmon"].get("ok")]
    testmon = sum(u["testmon"]["seconds"] for u in testmon_ok)
    changed = sum(len(u["broke"]) + len(u["fixed"]) for u in updates)

    def caught(tool: str) -> tuple[int, int]:
        scored = [m for m in mutants if m.get(tool) and not m[tool].get("error")]
        return sum(1 for m in scored if m[tool]["caught"]), len(scored)

    def failing_left_out(tool: str) -> tuple[int, int]:
        """Of the tests the mutants make fail, how many the selection left out."""
        scored = [
            m
            for m in mutants
            if m.get(tool) and not m[tool].get("error") and "killers_missed" in m[tool]
        ]
        return (
            sum(m[tool]["killers_missed"] for m in scored),
            sum(len(m.get("killers", [])) for m in scored),
        )

    def share(tool: str) -> float | None:
        values = [
            m[tool]["selected_tests"] / m[tool]["total_tests"]
            for m in mutants
            if m.get(tool) and m[tool].get("total_tests")
        ]
        return statistics.median(values) if values else None

    return {
        "repo": path.stem,
        "commits": len(updates),
        "skipped": sum(1 for r in records if r["type"] == "skipped"),
        "not_updated": sum(1 for u in updates if u["impacta"].get("action") == "kept"),
        "outcome_changes": changed,
        "impacta_missed": sum(len(u["impacta"]["missed"]) for u in updates),
        "testmon_missed": sum(len(u["testmon"]["missed"] or []) for u in testmon_ok),
        "testmon_ok": len(testmon_ok) == len(updates) and bool(updates),
        "mutants": {tool: caught(tool) for tool in ("impacta", "testmon")},
        "failing_left_out": {tool: failing_left_out(tool) for tool in ("impacta", "testmon")},
        "share": {tool: share(tool) for tool in ("impacta", "testmon")},
        "seconds": {"full": full, "impacta": impacta, "testmon": testmon},
        "tests": updates[-1]["full"]["tests"] if updates else 0,
    }


def render(results: Path) -> str:
    rows = [repo_summary(p) for p in sorted(results.glob("*.jsonl"))]
    lines = [
        "# History benchmark",
        "",
        "Each project's last commits, replayed in order as a developer would: at every",
        "commit Impacta and testmon pick tests with a map updated by their own runs, and",
        "the whole suite runs too, as the truth. Mutants are injected on the lines each",
        "commit changed.",
        "",
        "| Project | Tests | Commits | Real outcome changes | Missed (Impacta / testmon) "
        "| Mutants caught (Impacta / testmon) | Tests run, median (Impacta / testmon) "
        "| Time (full / Impacta / testmon) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    totals = {"commits": 0, "changes": 0, "im": 0, "tm": 0, "full": 0.0, "imt": 0.0, "tmt": 0.0}
    caught_totals = {"impacta": [0, 0], "testmon": [0, 0]}
    left_out = {"impacta": [0, 0], "testmon": [0, 0]}
    for r in rows:
        mi, mt = r["mutants"]["impacta"], r["mutants"]["testmon"]
        si, st = r["share"]["impacta"], r["share"]["testmon"]
        sec = r["seconds"]
        testmon_time = f"{sec['testmon']:.0f} s" if r["testmon_ok"] else "n/a"
        lines.append(
            f"| {r['repo']} | {r['tests']:,} | {r['commits']} | {r['outcome_changes']} "
            f"| {r['impacta_missed']} / {r['testmon_missed'] if r['testmon_ok'] else 'n/a'} "
            f"| {mi[0]}/{mi[1]} / {mt[0]}/{mt[1]} "
            f"| {_pct(si) if si is not None else '-'} / {_pct(st) if st is not None else '-'} "
            f"| {sec['full']:.0f} s / {sec['impacta']:.0f} s / {testmon_time} |"
        )
        totals["commits"] += r["commits"]
        totals["changes"] += r["outcome_changes"]
        totals["im"] += r["impacta_missed"]
        totals["tm"] += r["testmon_missed"]
        totals["full"] += sec["full"]
        totals["imt"] += sec["impacta"]
        totals["tmt"] += sec["testmon"]
        for tool in caught_totals:
            caught_totals[tool][0] += r["mutants"][tool][0]
            caught_totals[tool][1] += r["mutants"][tool][1]
            left_out[tool][0] += r["failing_left_out"][tool][0]
            left_out[tool][1] += r["failing_left_out"][tool][1]
    if rows:
        speedup = totals["full"] / totals["imt"] if totals["imt"] else float("inf")
        ci, ct = caught_totals["impacta"], caught_totals["testmon"]
        lines += [
            "",
            f"**{len(rows)} projects, {totals['commits']} commits.**",
            "",
            f"- Real outcome changes (regressions and fixes): {totals['changes']}; "
            f"missed by Impacta: {totals['im']}, by testmon: {totals['tm']}.",
            f"- Mutants caught: Impacta {ci[0]}/{ci[1]}, testmon {ct[0]}/{ct[1]}.",
            "- Every failing test selected (stricter): of the tests the mutants make fail, "
            f"Impacta left out {left_out['impacta'][0]} of {left_out['impacta'][1]}, "
            f"testmon {left_out['testmon'][0]} of {left_out['testmon'][1]}.",
            f"- Time over all commits: full suite {totals['full'] / 3600:.1f} h, "
            f"Impacta {totals['imt'] / 3600:.2f} h ({speedup:.1f}x faster, coverage included).",
        ]
        for r in rows:
            if r["not_updated"]:
                lines.append(
                    f"- **{r['repo']}: Impacta did not update its map at {r['not_updated']} "
                    f"of {r['commits']} commits.** Its numbers do not describe normal use."
                )
            if r["skipped"]:
                lines.append(f"- {r['repo']}: {r['skipped']} commits left out, not runnable.")
    stress = results / "stress.json"
    if stress.is_file():
        s = json.loads(stress.read_text(encoding="utf-8"))
        lines += [
            "",
            f"## Scale: {s['tests']:,} generated tests",
            "",
            "| Run | Time | Peak memory | Result |",
            "| --- | --- | --- | --- |",
        ]
        for key, label in (
            ("plain", "Plain pytest"),
            ("first", "First --impacta (records the map)"),
            ("no_change", "No change"),
            ("one_edit", "One-line edit"),
        ):
            run = s[key]
            lines.append(
                f"| {label} | {run['seconds']} s | {run['peak_mb']} MB | {run['summary']} |"
            )
        lines.append(f"\nMap: {s['map_mb']} MB.")
    return "\n".join(lines) + "\n"
