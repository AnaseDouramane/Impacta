"""Run the benchmark over repositories, in parallel, resuming where it stopped."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict
from pathlib import Path
from typing import Any

from impacta.llm.client import LLMClient, make_client
from impacta.results import CoverageRunError
from impacta_bench.baselines import filename_match, random_same_size, run_all
from impacta_bench.env import RepoEnv, checkout, prepare
from impacta_bench.fixes import fix_commits
from impacta_bench.manifest import RepoSpec
from impacta_bench.runner import (
    StaleMapError,
    SuiteRun,
    build_parent_map,
    commit_mutants,
    ground_truth,
    impacta_selection,
    run_suite,
)
from impacta_bench.sampling import candidate_commits, spread
from impacta_bench.tools import (
    ToolBuilds,
    build_tools,
    select_with_impacted,
    select_with_incremental,
    select_with_picked,
    select_with_testmon,
)

MUTATION, FIX = "mutation", "fix"  # where a record's bug comes from
MAX_SELECTED_KEPT = 200  # node ids kept per selection in the results, for analysis

Log = Callable[[str], None]


def results_path(results_dir: Path, spec: RepoSpec) -> Path:
    return results_dir / f"{spec.name}.jsonl"


def read_records(path: Path) -> Iterator[dict[str, Any]]:
    """Records already written; a line cut short by a crash is ignored."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            yield json.loads(line)
        except ValueError:
            continue


def _append(path: Path, record: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")
        handle.flush()


def run_repo(
    spec: RepoSpec,
    work_dir: Path,
    results_dir: Path,
    commits: int,
    mutants: int,
    seed: int,
    log: Log = print,
    llm: tuple[str, str] | None = None,
    multi: int = 0,
    multi_size: int = 3,
    fixes: int = 0,
    scope: str = "source",
    map_age: int = 0,
    compare: str = "all",
) -> Path:
    """Benchmark one repository, appending one JSON record per mutant.

    ``fixes`` real bug fixes are replayed after the mutants, each undone as
    one more change to select tests for. ``scope="tests"`` puts the mutants
    in test code outside the tests instead of the source, and ``map_age``
    records the map that many commits before the base.

    Re-running skips the commits and mutants already recorded, so an
    interrupted run resumes where it stopped.
    """
    path = results_path(results_dir, spec)
    previous = list(read_records(path))
    mutation = [r for r in previous if r.get("origin", MUTATION) == MUTATION]
    finished = {r["commit"] for r in mutation if r["type"] in ("commit-done", "commit-skipped")}
    done_mutants = {(r["commit"], r["mutant"]["id"]) for r in mutation if r["type"] == "mutant"}
    produced = sum(1 for r in mutation if r["type"] == "commit-done")

    env = prepare(spec, work_dir)
    client = make_client(*llm) if llm else None
    candidates = candidate_commits(env.root, spec)
    for commit in spread(candidates, commits):
        if produced >= commits:
            break
        if commit.sha in finished:
            continue
        chosen = commit_mutants(
            env, commit, mutants, seed, multi=multi, multi_size=multi_size, scope=scope
        )
        if not chosen:
            _append(path, {"type": "commit-skipped", "commit": commit.sha, "reason": "no mutants"})
            continue
        log(f"[{spec.name}] {commit.sha[:10]} {commit.subject[:60]}")
        try:
            build = build_parent_map(env, commit, map_age)
        except (CoverageRunError, StaleMapError) as exc:
            # Old commits can fail to collect with today's pytest or dependencies.
            reason = str(exc).splitlines()[0]
            _append(path, {"type": "commit-skipped", "commit": commit.sha, "reason": reason})
            log(f"[{spec.name}] skipped {commit.sha[:10]}: {reason}")
            continue
        tools = build_tools(env, compare)  # where the map was recorded
        for name, built in (("testmon", tools.testmon), ("incremental", tools.incremental)):
            if not built.ok:
                log(
                    f"[{spec.name}] {name} could not record {commit.sha[:10]}: {built.error[-200:]}"
                )
        checkout(env.root, commit.sha)
        baseline = run_suite(env)
        for mutant in chosen:
            if (commit.sha, mutant.id) in done_mutants:
                continue
            record = _mutant_record(env, commit, mutant, build, baseline, client, tools)
            record["scope"] = scope
            _append(path, record)
        _append(path, {"type": "commit-done", "commit": commit.sha})
        produced += 1
    if fixes > 0:
        _replay_fixes(env, path, previous, fixes, client, log, compare)
    checkout(env.root, spec.ref)
    return path


def _replay_fixes(
    env: RepoEnv,
    path: Path,
    previous: list[dict[str, Any]],
    count: int,
    client: LLMClient | None,
    log: Log,
    compare: str = "all",
) -> None:
    """Undo up to ``count`` real bug fixes, one record each."""
    replayed = [r for r in previous if r.get("origin") == FIX]
    finished = {r["commit"] for r in replayed if r["type"] in ("commit-done", "commit-skipped")}
    produced = sum(1 for r in replayed if r["type"] == "commit-done")
    candidates = fix_commits(env.root, env.spec)
    by_sha = {fix.commit.sha: fix for fix in candidates}
    for sampled in spread([fix.commit for fix in candidates], count):
        if produced >= count:
            break
        if sampled.sha in finished:
            continue
        fix = by_sha[sampled.sha]
        commit = fix.replay()
        log(f"[{env.spec.name}] fix {commit.sha[:10]} {commit.subject[:60]}")
        try:
            build = build_parent_map(env, commit)  # at the fix: the commit is its own parent
        except CoverageRunError as exc:
            reason = str(exc).splitlines()[0]
            _append(
                path,
                {"type": "commit-skipped", "origin": FIX, "commit": commit.sha, "reason": reason},
            )
            continue
        tools = build_tools(env, compare)
        checkout(env.root, commit.sha)
        baseline = run_suite(env)
        record = _mutant_record(env, commit, fix.reversion(), build, baseline, client, tools)
        record["origin"] = FIX
        record["fix"] = {"parent": fix.commit.parent, "tests": list(fix.test_files)}
        _append(path, record)
        _append(path, {"type": "commit-done", "origin": FIX, "commit": commit.sha})
        produced += 1


def _mutant_record(
    env: RepoEnv,
    commit: Any,
    mutant: Any,
    build: Any,
    baseline: SuiteRun,
    llm: LLMClient | None = None,
    tools: ToolBuilds | None = None,
) -> dict[str, Any]:
    truth = ground_truth(env, commit, mutant, baseline.failing, baseline=baseline)
    selections = []
    if truth.status != "timeout":
        impacta = impacta_selection(env, commit, truth)
        selections = [
            impacta,
            impacta_selection(env, commit, truth, use_map=False),
            filename_match(env, commit, truth),
            random_same_size(impacta.selected_tests, truth, mutant.id),
            run_all(truth),
        ]
        if tools is not None and tools.which != "none":
            selections.append(select_with_testmon(env, tools.testmon, truth))
        if tools is not None and tools.which == "all":
            selections += [
                select_with_picked(env, commit, truth),
                select_with_impacted(env, commit, truth),
                select_with_incremental(env, tools.incremental, truth),
            ]
        if llm is not None:
            selections.insert(1, impacta_selection(env, commit, truth, llm=llm))
    record: dict[str, Any] = {
        "type": "mutant",
        "origin": MUTATION,
        "repo": env.spec.name,
        "commit": commit.sha,
        "parent": commit.parent,
        "subject": commit.subject,
        "mutant": {
            **asdict(mutant),
            "id": mutant.id,
            "path": mutant.path,
            "paths": list(mutant.paths),
            "line": mutant.line,
            "size": mutant.size,
        },
        "status": truth.status,
        "killers": sorted(truth.killers),
        "flaky": sorted(truth.flaky),
        "suite_seconds": round(truth.suite.seconds, 3),
        "map": {
            "tests": build.tests,
            "files": build.files,
            "seconds": round(build.seconds, 3),
            "commit": build.commit,
            "age": build.age,
        },
        "testmon": (
            {"ok": tools.testmon.ok, "seconds": round(tools.testmon.seconds, 3)} if tools else None
        ),
        "tools": tools.to_record() if tools else None,
        "selections": [],
    }
    for outcome in selections:
        data = asdict(outcome)
        data["selected"] = data["selected"][:MAX_SELECTED_KEPT]
        record["selections"].append(data)
    return record


def run_many(
    specs: list[RepoSpec],
    work_dir: Path,
    results_dir: Path,
    commits: int,
    mutants: int,
    seed: int,
    jobs: int = 1,
    llm: tuple[str, str] | None = None,
    multi: int = 0,
    multi_size: int = 3,
    fixes: int = 0,
    scope: str = "source",
    map_age: int = 0,
    compare: str = "all",
) -> list[Path]:
    """Benchmark several repositories, ``jobs`` at a time."""
    if jobs <= 1:
        return [
            run_repo(
                spec,
                work_dir,
                results_dir,
                commits,
                mutants,
                seed,
                llm=llm,
                multi=multi,
                multi_size=multi_size,
                fixes=fixes,
                scope=scope,
                map_age=map_age,
                compare=compare,
            )
            for spec in specs
        ]
    paths = []
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        futures = {
            pool.submit(
                run_repo,
                spec,
                work_dir,
                results_dir,
                commits,
                mutants,
                seed,
                print,
                llm=llm,
                multi=multi,
                multi_size=multi_size,
                fixes=fixes,
                scope=scope,
                map_age=map_age,
                compare=compare,
            ): spec
            for spec in specs
        }
        for future in as_completed(futures):
            try:
                paths.append(future.result())
            except Exception as exc:  # one repository failing must not stop the others
                print(f"[{futures[future].name}] failed: {type(exc).__name__}: {exc}")
    return sorted(paths)
