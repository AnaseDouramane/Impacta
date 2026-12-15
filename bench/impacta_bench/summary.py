"""Collect the per-mutant records into one summary file."""

from __future__ import annotations

import json
import platform
import subprocess
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from impacta import __version__
from impacta_bench.manifest import load_manifest
from impacta_bench.metrics import summarize
from impacta_bench.orchestrate import read_records

SUMMARY_FILE = "summary.json"
ORIGINS = {"mutation": "injected", "fix": "real fix undone"}
REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def impacta_commit() -> str | None:
    """The last commit that changed Impacta's code, marked if the code has changed since.

    Held-out results are only meaningful for code frozen before they were run,
    so the summary says which code that was. Commits to the benchmark or the
    docs do not count: they do not change what Impacta selects.
    """
    try:
        sha = subprocess.run(
            ["git", "log", "-1", "--format=%H", "--", "src"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain", "--", "src"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    return f"{sha}-dirty" if dirty else sha


def load_results(results_dir: Path) -> dict[str, list[dict[str, Any]]]:
    """Mutant records per repository."""
    return {
        path.stem: [r for r in read_records(path) if r.get("type") == "mutant"]
        for path in sorted(results_dir.glob("*.jsonl"))
    }


def build_summary(results_dir: Path) -> dict[str, Any]:
    by_repo = load_results(results_dir)
    specs = {spec.name: spec for spec in load_manifest()}
    everything = [record for records in by_repo.values() for record in records]

    def kind(record: dict[str, Any]) -> str:
        spec = specs.get(record["repo"])
        return spec.kind if spec else "library"

    def size(record: dict[str, Any]) -> str:
        return "multi-line" if record["mutant"].get("size", 1) > 1 else "single-line"

    def origin(record: dict[str, Any]) -> str:
        return ORIGINS[record.get("origin", "mutation")]

    mutants = [record for record in everything if record.get("origin", "mutation") == "mutation"]
    held_out = {specs[name].held_out for name in by_repo if name in specs}
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "impacta_version": __version__,
        "impacta_commit": impacta_commit(),
        "set": "mixed"
        if len(held_out) > 1
        else ("held-out" if True in held_out else "development"),
        "python": platform.python_version(),
        "scopes": sorted({record.get("scope", "source") for record in everything}),
        "map_ages": sorted({(record.get("map") or {}).get("age", 0) for record in everything}),
        "overall": _section(everything),
        "kinds": _grouped(everything, kind),
        "sizes": _grouped(mutants, size),
        "origins": _grouped(everything, origin),
        "repos": {
            name: {
                **_section(records),
                "ref": specs[name].ref if name in specs else None,
                "kind": specs[name].kind if name in specs else "library",
            }
            for name, records in by_repo.items()
        },
    }


def _grouped(
    records: list[dict[str, Any]], key: Callable[[dict[str, Any]], str]
) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        groups.setdefault(key(record), []).append(record)
    return {name: _section(group) for name, group in sorted(groups.items())}


def write_summary(results_dir: Path) -> Path:
    path = results_dir / SUMMARY_FILE
    path.write_text(json.dumps(build_summary(results_dir), indent=2) + "\n", encoding="utf-8")
    return path


def _section(records: list[dict[str, Any]]) -> dict[str, Any]:
    statuses = Counter(record["status"] for record in records)
    tests = [record["map"]["tests"] for record in records]
    return {
        "commits": len({record["commit"] for record in records}),
        "mutants": len(records),
        "killed": statuses.get("killed", 0),
        "survived": statuses.get("survived", 0),
        "timeout": statuses.get("timeout", 0),
        "suite_tests": max(tests) if tests else 0,
        "strategies": [asdict(summary) for summary in summarize(records)],
    }
