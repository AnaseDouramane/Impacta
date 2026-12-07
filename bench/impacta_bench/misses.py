"""Explain why a selection missed a bug the full suite catches."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from impacta.store import CoverageMap
from impacta_bench.env import RepoEnv
from impacta_bench.runner import bench_config, build_parent_map
from impacta_bench.sampling import SampledCommit

CATEGORIES = {
    "unknown-test": "the killing test did not exist (or had another id) at the parent commit",
    "file-not-run": "the killing test never ran the mutated file at the parent commit; "
    "it reaches the new code through a path the commit added",
    "lines-not-run": "the killing test ran the file but none of the changed lines at the parent "
    "commit; the commit added a new branch that only this test exercises",
    "graph-gap": "the change fell back to the import graph, and the killing test does not "
    "import the changed module (dynamic import, plugin or fixture)",
}


def diagnose(
    store: CoverageMap, paths: str | Iterable[str], killers: Iterable[str], fallback: bool
) -> str:
    """Pick the category that best explains a miss, from the parent's coverage map."""
    paths = [paths] if isinstance(paths, str) else list(paths)
    known = set(store.test_results()) | _all_tests(store)
    killers = list(killers)
    if not any(k in known for k in killers):
        return "unknown-test"
    if fallback:
        return "graph-gap"
    every_line = set(range(1, 100_000))
    file_tests = {test for path in paths for test in store.tests_covering(path, every_line)}
    if not any(k in file_tests for k in killers):
        return "file-not-run"
    return "lines-not-run"


def _all_tests(store: CoverageMap) -> set[str]:
    return {str(row[0]) for row in store.connection.execute("SELECT nodeid FROM test")}


def annotate(record: dict[str, Any], env: RepoEnv) -> dict[str, Any]:
    """Add a ``miss`` category to every selection that missed, rebuilding the parent map."""
    missed = [
        s for s in record["selections"] if not s["caught"] and s["strategy"].startswith("impacta")
    ]
    if record["status"] != "killed" or not missed or all("miss" in s for s in missed):
        return record
    commit = SampledCommit(record["commit"], record["parent"], record["subject"], ())
    build_parent_map(env, commit)
    paths = record["mutant"].get("paths") or [record["mutant"]["path"]]
    with CoverageMap.open(bench_config(env)) as store:
        for selection in missed:
            fallback = (
                any(path in selection.get("fallback_files", {}) for path in paths)
                or selection["strategy"] == "impacta-static"
            )
            selection["miss"] = diagnose(store, paths, record["killers"], fallback)
    return record


def annotate_file(path: Path, env: RepoEnv) -> int:
    """Annotate every record in a results file in place; returns the number of misses."""
    lines = path.read_text(encoding="utf-8").splitlines()
    out, count = [], 0
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if record.get("type") == "mutant":
            record = annotate(record, env)
            count += sum(1 for s in record["selections"] if "miss" in s)
        out.append(json.dumps(record, sort_keys=True))
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return count


def miss_table(
    records: Iterable[dict[str, Any]], strategy: str = "impacta"
) -> list[tuple[str, int]]:
    """How often each category explains a miss of ``strategy``."""
    counts: Counter[str] = Counter()
    for record in records:
        for selection in record.get("selections", []):
            if selection["strategy"] == strategy and "miss" in selection:
                counts[selection["miss"]] += 1
    return counts.most_common()
