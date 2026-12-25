"""Re-score Impacta on changes already benchmarked, with the code as it is now.

A results file holds, for every mutant and replayed fix, the tests the full
suite showed failing. That ground truth does not depend on Impacta, so a
change to Impacta can be checked against it without running the suite
again: rebuild each map the record used, apply the change, select, and
compare with what the frozen code selected.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass
from itertools import groupby
from pathlib import Path
from typing import Any

from impacta_bench.env import RepoEnv, checkout
from impacta_bench.fixes import Reversion
from impacta_bench.mutation import Change, MultiMutant, Mutant
from impacta_bench.runner import bench_config, build_parent_map, covers
from impacta_bench.sampling import SampledCommit

_MUTANT_FIELDS = ("path", "line", "start", "end", "operator", "original", "replacement")


def rebuild_change(raw: dict[str, Any]) -> Change:
    """The mutant or reverted fix a record describes."""
    if raw.get("operator") == "revert":
        return Reversion(raw["commit"], raw["parent"], tuple(raw["files"]), int(raw["lines"]))
    if raw.get("operator") == "multi":
        parts = tuple(Mutant(**{k: part[k] for k in _MUTANT_FIELDS}) for part in raw["parts"])
        return MultiMutant(parts)
    return Mutant(**{k: raw[k] for k in _MUTANT_FIELDS})


@dataclass
class Replayed:
    """One record scored again."""

    repo: str
    mutant: str
    origin: str
    scope: str
    map_age: int
    killers: int
    caught_before: bool
    caught_now: bool
    same_selection: bool
    selected_before: int
    selected_now: int  # individual tests, counted against the tests the record saw
    total: int
    seconds: float


def _impacta(record: dict[str, Any]) -> dict[str, Any] | None:
    for selection in record.get("selections", []):
        if selection.get("strategy") == "impacta":
            return dict(selection)
    return None


def records(path: Path) -> Iterator[dict[str, Any]]:
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if record.get("type") == "mutant" and record.get("status") == "killed":
            yield record


def replay(
    env: RepoEnv, chosen: Iterable[dict[str, Any]], log: Callable[[str], None] = print
) -> list[Replayed]:
    """Score Impacta again on ``chosen`` records of one repository."""
    from impacta.engine import select

    out: list[Replayed] = []

    def key(record: dict[str, Any]) -> tuple[str, str]:
        return record["commit"], record["map"]["commit"]

    for (sha, map_sha), group in groupby(sorted(chosen, key=key), key=key):
        items = list(group)
        first = items[0]
        try:
            build_parent_map(env, SampledCommit(sha, map_sha, first["subject"], ()))
        except Exception as exc:  # an old commit that no longer builds: skip it, say so
            log(f"[{env.spec.name}] cannot rebuild the map at {map_sha[:10]}: {exc}")
            continue
        for record in items:
            before = _impacta(record)
            if before is None:
                continue
            checkout(env.root, sha)
            rebuild_change(record["mutant"]).apply_to(env.root)
            started = time.perf_counter()
            selection = select(bench_config(env), base=record["parent"])
            seconds = time.perf_counter() - started
            killers = set(record["killers"])
            chosen_ids = selection.nodeids
            caught = selection.needs_full_suite or any(
                covers(s, k) for s in chosen_ids for k in killers
            )
            known = before.get("selected", [])
            truncated = len(known) >= 200
            same = (
                not truncated
                and sorted(chosen_ids) == sorted(known)
                and selection.needs_full_suite == before.get("full_suite", False)
            )
            out.append(
                Replayed(
                    repo=env.spec.name,
                    mutant=record["mutant"]["id"],
                    origin=record.get("origin", "mutation"),
                    scope=record.get("scope", "source"),
                    map_age=int(record["map"].get("age", 0)),
                    killers=len(killers),
                    caught_before=bool(before["caught"]),
                    caught_now=caught,
                    same_selection=same,
                    selected_before=int(before["selected_tests"]),
                    selected_now=_count(selection, before, env),
                    total=int(before.get("total_tests", 0)),
                    seconds=round(seconds, 4),
                )
            )
    checkout(env.root, env.spec.ref)
    return out


def _count(selection: Any, before: dict[str, Any], env: RepoEnv) -> int:
    """How many tests the selection names, as the record would have counted them.

    A selection that differs from the record's is counted against the tests
    the map knows, plus one for each id it does not know (a new test).
    """
    from impacta.store import CoverageMap

    if selection.needs_full_suite:
        return int(before.get("total_tests", 0))
    if sorted(selection.nodeids) == sorted(before.get("selected", [])):
        return int(before["selected_tests"])
    with CoverageMap.open(bench_config(env)) as store:
        known = store.test_ids()
    # A test can be named twice: by its function, and by one of its cases.
    found: set[str] = set()
    for chosen in selection.nodeids:
        found.update([nodeid for nodeid in known if covers(chosen, nodeid)] or [chosen])
    return len(found)


def write(path: Path, rows: list[Replayed]) -> None:
    with path.open("a", encoding="utf-8") as out:
        for row in rows:
            out.write(json.dumps(asdict(row), sort_keys=True) + "\n")
