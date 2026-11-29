"""Collect the per-mutant records into one summary file."""

from __future__ import annotations

import json
import platform
from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from impacta import __version__
from impacta_bench.manifest import load_manifest
from impacta_bench.metrics import summarize
from impacta_bench.orchestrate import read_records

SUMMARY_FILE = "summary.json"


def load_results(results_dir: Path) -> dict[str, list[dict[str, Any]]]:
    """Mutant records per repository."""
    return {
        path.stem: [r for r in read_records(path) if r.get("type") == "mutant"]
        for path in sorted(results_dir.glob("*.jsonl"))
    }


def build_summary(results_dir: Path) -> dict[str, Any]:
    by_repo = load_results(results_dir)
    refs = {spec.name: spec.ref for spec in load_manifest()}
    everything = [record for records in by_repo.values() for record in records]
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "impacta_version": __version__,
        "python": platform.python_version(),
        "overall": _section(everything),
        "repos": {
            name: {**_section(records), "ref": refs.get(name)} for name, records in by_repo.items()
        },
    }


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
