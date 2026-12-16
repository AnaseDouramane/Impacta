"""Every tool on the changes the held-out rounds already measured.

The second round recorded, for hundreds of bugs, real fixes undone and edits
to test code, which tests the full suite showed failing, and what Impacta,
pytest-testmon and pytest-picked selected. That ground truth does not depend
on any tool, so more tools can be scored on exactly the same changes without
running the suite once per change again:

- the state of the tools that keep one (Impacta's map, pytest-incremental's
  record) is rebuilt where the round built it;
- the suite runs once per commit, without any change, for the test list and
  durations;
- each change is applied, and every tool selects.

Impacta is scored again with the code as it is now; testmon and picked keep
the selection the round recorded (their versions are pinned, so they would
select the same).
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable
from itertools import groupby
from pathlib import Path
from typing import Any

from impacta_bench.env import RepoEnv, checkout
from impacta_bench.replay import rebuild_change
from impacta_bench.runner import (
    GroundTruth,
    SelectionOutcome,
    bench_config,
    build_parent_map,
    evaluate,
    run_suite,
)
from impacta_bench.sampling import SampledCommit
from impacta_bench.tools import build_incremental, select_with_impacted, select_with_incremental

RECORDED = ("testmon", "picked")


def _brief(outcome: SelectionOutcome) -> dict[str, Any]:
    return {
        "caught": outcome.caught,
        "selected_tests": outcome.selected_tests,
        "total_tests": outcome.total_tests,
        "selected_seconds": round(outcome.selected_seconds, 4),
        "total_seconds": round(outcome.total_seconds, 4),
        "full_suite": outcome.full_suite,
        "seconds": round(outcome.seconds, 4),
        "error": outcome.error,
    }


def compare(
    env: RepoEnv,
    records: Iterable[dict[str, Any]],
    scenario: str,
    out: Path,
    log: Callable[[str], None] = print,
) -> int:
    """Score every tool on ``records`` of one repository; one JSON line each in ``out``."""
    from impacta.engine import select

    done = {
        json.loads(line)["mutant"]
        for line in (out.read_text(encoding="utf-8").splitlines() if out.exists() else [])
    }
    written = 0

    def key(record: dict[str, Any]) -> tuple[str, str]:
        return record["commit"], record["map"]["commit"]

    chosen = [r for r in records if r["mutant"]["id"] not in done]
    for (sha, map_sha), group in groupby(sorted(chosen, key=key), key=key):
        items = list(group)
        first = items[0]
        commit = SampledCommit(sha, map_sha, first["subject"], ())
        try:
            build_parent_map(env, commit)
        except Exception as exc:  # an old commit that no longer builds: say so, go on
            log(f"[{env.spec.name}] cannot rebuild the map at {map_sha[:10]}: {exc}")
            continue
        incremental = build_incremental(env)  # at the map's commit, like testmon's data
        checkout(env.root, sha)
        baseline = run_suite(env)
        for record in items:
            checkout(env.root, sha)
            rebuild_change(record["mutant"]).apply_to(env.root)
            truth = GroundTruth("killed", set(record["killers"]), baseline, baseline)
            started = time.perf_counter()
            selection = select(bench_config(env), base=record["parent"])
            impacta = evaluate(
                "impacta",
                selection.nodeids,
                selection.needs_full_suite,
                truth,
                time.perf_counter() - started,
            )
            parent = SampledCommit(sha, record["parent"], record["subject"], ())
            tools = {
                "impacta": _brief(impacta),
                "impacted": _brief(select_with_impacted(env, parent, truth)),
                "incremental": _brief(select_with_incremental(env, incremental, truth)),
            }
            for selection_record in record.get("selections", []):
                name = selection_record.get("strategy")
                if name in RECORDED:
                    tools[name] = {
                        k: selection_record.get(k)
                        for k in (
                            "caught",
                            "selected_tests",
                            "total_tests",
                            "selected_seconds",
                            "total_seconds",
                            "full_suite",
                            "seconds",
                            "error",
                        )
                    }
            row = {
                "repo": env.spec.name,
                "scenario": scenario,
                "mutant": record["mutant"]["id"],
                "origin": record.get("origin", "mutation"),
                "scope": record.get("scope", "source"),
                "map_age": int(record["map"].get("age", 0)),
                "killers": len(record["killers"]),
                "tools": tools,
            }
            with out.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, sort_keys=True) + "\n")
            written += 1
    checkout(env.root, env.spec.ref)
    return written
