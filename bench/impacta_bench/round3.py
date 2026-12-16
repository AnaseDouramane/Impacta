"""Summaries for the replay and the chain benchmarks, as Markdown."""

from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Any

from impacta_bench.metrics import wilson


def _rows(directory: Path) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for path in sorted(directory.glob("*.jsonl")):
        out[path.stem] = [
            json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line
        ]
    return out


def _pct(value: float) -> str:
    return f"{value:.1%}"


def replay_report(new_dir: Path, old_dir: Path) -> str:
    """Compare the current code with the previous one on the same recorded changes."""
    new, old = _rows(new_dir), _rows(old_dir)
    lines = [
        "| Project | Changes | Caught before | Caught now | Same selection | "
        "Tests run before | Tests run now | Selection time (median) |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    totals = {"n": 0, "before": 0, "now": 0, "same": 0, "sb": 0.0, "sn": 0.0}
    times: list[float] = []
    for repo in sorted(new):
        by_id_old = {r["mutant"]: r for r in old.get(repo, [])}
        rows = [r for r in new[repo] if r["mutant"] in by_id_old]
        if not rows:
            continue
        before = sum(by_id_old[r["mutant"]]["caught_now"] for r in rows)
        now = sum(r["caught_now"] for r in rows)
        same = sum(r["selected_now"] == by_id_old[r["mutant"]]["selected_now"] for r in rows)
        share_before = statistics.mean(
            by_id_old[r["mutant"]]["selected_now"] / r["total"] for r in rows if r["total"]
        )
        share_now = statistics.mean(r["selected_now"] / r["total"] for r in rows if r["total"])
        median_time = statistics.median(r["seconds"] for r in rows)
        times += [r["seconds"] for r in rows]
        lines.append(
            f"| {repo} | {len(rows)} | {before} | {now} | {same} | {_pct(share_before)} | "
            f"{_pct(share_now)} | {median_time:.2f} s |"
        )
        totals["n"] += len(rows)
        totals["before"] += before
        totals["now"] += now
        totals["same"] += same
        totals["sb"] += share_before * len(rows)
        totals["sn"] += share_now * len(rows)
    n = int(totals["n"])
    if n:
        lines.append(
            f"| **all** | **{n}** | **{int(totals['before'])}** | **{int(totals['now'])}** | "
            f"**{int(totals['same'])}** | **{_pct(totals['sb'] / n)}** | "
            f"**{_pct(totals['sn'] / n)}** | **{statistics.median(times):.2f} s** |"
        )
    return "\n".join(lines)


def chain_report(chain_dir: Path) -> str:
    """How a map updated by every run, never rebuilt, did along real history."""
    data = _rows(chain_dir)
    lines = [
        "| Project | Commits | Full runs | Tests run per commit (median) | Bugs | "
        "Impacta caught | Impacta tests run | testmon caught | testmon tests run | "
        "Lines the fresh map has and the updated one lacks |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    all_bugs = caught = testmon_caught = testmon_bugs = 0
    shares: list[float] = []
    testmon_shares: list[float] = []
    for repo, rows in sorted(data.items()):
        updates = [r for r in rows if r["type"] == "update"]
        bugs = [r for r in rows if r["type"] == "mutant" and r.get("status") == "killed"]
        drift = next((r for r in rows if r["type"] == "drift"), None)
        start = next((r for r in rows if r["type"] == "start"), None)
        suite = start["map"]["tests"] if start else 0
        ran = [u["impacta"]["ran"] / suite for u in updates if suite]
        full = sum(u["impacta"]["full_suite"] for u in updates)
        got = sum(b["impacta"]["caught"] for b in bugs)
        share = [b["impacta"]["selected_tests"] / b["impacta"]["total_tests"] for b in bugs]
        usable = [b for b in bugs if not b["testmon"]["error"]]
        tm_got = sum(b["testmon"]["caught"] for b in usable)
        tm_share = [b["testmon"]["selected_tests"] / b["testmon"]["total_tests"] for b in usable]
        all_bugs += len(bugs)
        caught += got
        testmon_bugs += len(usable)
        testmon_caught += tm_got
        shares += share
        testmon_shares += tm_share
        drift_cell = (
            f"{drift['lines_only_fresh']} of {drift['lines_fresh']:,}" if drift else "unfinished"
        )
        lines.append(
            f"| {repo} | {len(updates)} | {full} | "
            f"{_pct(statistics.median(ran)) if ran else '-'} | {len(bugs)} | {got} | "
            f"{_pct(statistics.mean(share)) if share else '-'} | "
            f"{f'{tm_got}/{len(usable)}' if usable else ('could not run' if bugs else '-')} | "
            f"{_pct(statistics.mean(tm_share)) if tm_share else '-'} | {drift_cell} |"
        )
    if all_bugs:
        low, high = wilson(all_bugs - caught, all_bugs)
        lines += [
            "",
            f"Impacta caught {caught} of {all_bugs} bugs (miss rate {low:.1%} to {high:.1%}, "
            f"95% confidence), running {_pct(statistics.mean(shares))} of the tests on "
            f"average. testmon caught {testmon_caught} of the {testmon_bugs} it could run on, "
            f"running {_pct(statistics.mean(testmon_shares)) if testmon_shares else '-'}.",
        ]
    return "\n".join(lines)


TOOL_NAMES = {
    "impacta": "Impacta",
    "testmon": "pytest-testmon",
    "picked": "pytest-picked",
    "impacted": "pytest-impacted",
    "incremental": "pytest-incremental",
}
SCENARIOS = {
    "source": "Bugs in source code and real fixes undone",
    "tests": "Edits to test code (fixtures, helpers, conftest)",
    "stale": "Map or tool data 10 commits old",
    "chain": "Day to day: 20 real commits, data updated by every run",
}


def _tool_rows(rows: list[dict[str, Any]]) -> list[str]:
    """One table row per tool over ``rows`` (each with a ``tools`` mapping)."""
    lines = [
        "| Tool | Caught | Miss rate (95%) | Tests run (mean) | Tests run (median) | "
        "Test time (mean) | Could not run |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for tool, label in TOOL_NAMES.items():
        scored = [r["tools"][tool] for r in rows if tool in r["tools"]]
        usable = [s for s in scored if not s.get("error")]
        if not usable:
            lines.append(f"| {label} | - | - | - | - | - | {len(scored)} |")
            continue
        caught = sum(bool(s["caught"]) for s in usable)
        low, high = wilson(len(usable) - caught, len(usable))
        shares = [s["selected_tests"] / s["total_tests"] for s in usable if s["total_tests"]]
        times = [
            s["selected_seconds"] / s["total_seconds"] for s in usable if s.get("total_seconds")
        ]
        lines.append(
            f"| {label} | {caught}/{len(usable)} | {low:.1%} to {high:.1%} | "
            f"{_pct(statistics.mean(shares))} | {_pct(statistics.median(shares))} | "
            f"{_pct(statistics.mean(times)) if times else '-'} | {len(scored) - len(usable)} |"
        )
    return lines


def compare_rows(directory: Path) -> dict[str, list[dict[str, Any]]]:
    """Scored changes by scenario, from ``compare`` output."""
    by_scenario: dict[str, list[dict[str, Any]]] = {}
    for rows in _rows(directory).values():
        for row in rows:
            by_scenario.setdefault(row["scenario"], []).append(row)
    return by_scenario


def chain_rows(directory: Path) -> list[dict[str, Any]]:
    """The chain's bugs, shaped like ``compare`` rows."""
    out = []
    for repo, rows in _rows(directory).items():
        for row in rows:
            if row["type"] != "mutant" or row.get("status") != "killed":
                continue
            tools = {name: row[name] for name in TOOL_NAMES if name in row}
            out.append({"repo": repo, "scenario": "chain", "tools": tools})
    return out


def five_tool_report(compare_dir: Path, chain_dir: Path) -> str:
    """Every scenario, every tool."""
    sections = []
    scenarios = compare_rows(compare_dir)
    scenarios["chain"] = chain_rows(chain_dir)
    for key, title in SCENARIOS.items():
        rows = scenarios.get(key, [])
        if not rows:
            continue
        repos = len({r["repo"] for r in rows})
        sections.append(f"### {title}\n\n{len(rows)} changes on {repos} projects.\n")
        sections.append("\n".join(_tool_rows(rows)))
    return "\n\n".join(sections)
