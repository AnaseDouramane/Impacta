"""Follow real history with a map that every run updates and nothing rebuilds.

This is how a developer uses Impacta day to day: the map is recorded once,
then each run selects the tests the changes since the previous run affect,
runs them, and folds what they ran back into the map. Over many commits,
mistakes in that update would pile up. This benchmark looks for them.

From a starting commit, the map is recorded once. Then for each following
commit of the first-parent history:

1. update: check the commit out, select since the last run, run the
   selection with coverage, fold it in (testmon does the same with
   ``pytest --testmon``);
2. check: run the whole suite at that commit, without coverage. Its time is
   what a developer without Impacta waits; a test whose outcome changed
   since the previous commit (a real regression, or a fix) had to be among
   the tests each tool ran;
3. probe: put a few mutants on the lines the commit changed, and for each
   one compare what Impacta and testmon would select with the tests the
   full suite shows failing.

At the end, a map recorded from scratch at the last commit is compared
with the one that was updated all along.
"""

from __future__ import annotations

import json
import tempfile
import time
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path
from typing import Any

from impacta.coverage import read_results
from impacta.coverage_plugin import ENV_REPORT
from impacta.results import CoverageRunError
from impacta_bench.env import DISABLE_TOOLS, BenchError, RepoEnv, checkout, git, prepare
from impacta_bench.manifest import RepoSpec
from impacta_bench.runner import (
    SuiteRun,
    bench_config,
    commit_mutants,
    evaluate,
    ground_truth,
    run_suite,
)
from impacta_bench.sampling import SampledCommit, _in_paths
from impacta_bench.tools import (
    ToolBuild,
    _pytest,
    build_incremental,
    build_testmon,
    select_with_impacted,
    select_with_incremental,
    select_with_picked,
    select_with_testmon,
    update_incremental,
)


def _history(env: RepoEnv, steps: int) -> list[SampledCommit]:
    """The last ``steps`` first-parent commits up to the pinned ref, oldest first,
    after the commit the chain starts from."""
    log = git(
        env.root, "log", "--first-parent", f"--max-count={steps + 1}", "--format=%H", env.spec.ref
    )
    shas = list(reversed(log.split()))
    commits = []
    for parent, sha in pairwise(shas):
        changed = git(env.root, "diff", "--name-only", "--diff-filter=M", parent, sha).split()
        sources = tuple(
            path
            for path in changed
            if path.endswith(".py") and _in_paths(path, env.spec.source_paths)
        )
        subject = git(env.root, "log", "-1", "--format=%s", sha).strip()
        commits.append(SampledCommit(sha, parent, subject, sources))
    return commits


def _record_full(env: RepoEnv) -> dict[str, Any]:
    """Record the map from the whole suite, as the first ``pytest --impacta`` would."""
    from impacta.coverage import run_with_coverage
    from impacta.recording import finish_run, start_build

    config = bench_config(env)
    for leftover in config.store_path.glob("map*"):
        leftover.unlink()
    start = start_build(config)
    started = time.perf_counter()
    run = run_with_coverage(
        config,
        list(env.spec.test_paths),
        python=str(env.python),
        pytest_args=[*DISABLE_TOOLS, *env.spec.pytest_args],
        timeout=env.spec.timeout * 3,
    )
    from impacta.languages import language_for

    recorded = finish_run(
        config,
        start,
        run.results,
        language_for(config).read_coverage(run, config),
        collection=run.collection,
        whole_suite=True,
        runner=str(env.python),
    )
    if recorded.action != "built":
        # Without a map every later commit would show Impacta selecting nothing.
        raise BenchError(f"{env.spec.name}: Impacta recorded no map: {recorded.detail}")
    return {
        "action": recorded.action,
        "tests": len(run.results),
        "seconds": round(time.perf_counter() - started, 3),
    }


def _update(env: RepoEnv) -> tuple[dict[str, Any], set[str]]:
    """One developer run: select since the last run, run that, fold it in.

    Returns the record and the tests that ran.
    """
    from impacta.coverage import run_with_coverage
    from impacta.engine import select
    from impacta.languages import language_for
    from impacta.recording import finish_run, start_run
    from impacta.store import CoverageSnapshot

    config = bench_config(env)
    started = time.perf_counter()
    selection = select(config)
    selecting = time.perf_counter() - started
    start = start_run(config, selection)
    tests = list(env.spec.test_paths) if selection.needs_full_suite else selection.nodeids
    ran: set[str] = set()
    running = time.perf_counter()
    if tests:
        run = run_with_coverage(
            config,
            tests,
            python=str(env.python),
            pytest_args=[*DISABLE_TOOLS, *env.spec.pytest_args],
            timeout=env.spec.timeout * 3,
        )
        ran = set(run.results)
        recorded = finish_run(
            config,
            start,
            run.results,
            language_for(config).read_coverage(run, config),
            collection=run.collection,
            whole_suite=False,
            runner=str(env.python),
        )
        running = time.perf_counter() - running
    else:
        running = 0.0
        recorded = finish_run(
            config,
            start,
            {},
            CoverageSnapshot(by_test={}, import_time={}),
            collection=None,
            whole_suite=False,
        )
    return {
        "selected": len(selection.nodeids),
        "full_suite": selection.needs_full_suite,
        "full_suite_reasons": selection.full_suite_reasons,
        "changed_files": len(selection.changed_files),
        "ran": len(ran),
        "select_seconds": round(selecting, 4),
        "run_seconds": round(running, 3),  # with coverage, folding the run into the map
        "action": recorded.action,
        "detail": recorded.detail,
        "pending": recorded.pending,
    }, ran


def _testmon_update(env: RepoEnv) -> tuple[dict[str, Any], set[str]]:
    """``pytest --testmon``: select, run and update in one go. Returns the tests it ran."""
    with tempfile.TemporaryDirectory(prefix="impacta-bench-") as tmp:
        report = Path(tmp) / "results.json"
        started = time.perf_counter()
        result = _pytest(
            env,
            ["--testmon"],
            timeout=env.spec.timeout * 3,
            last=["-p", "impacta.coverage_plugin"],
            extra_env={ENV_REPORT: str(report)},
        )
        seconds = time.perf_counter() - started
        ran = set(read_results(report))  # one file per pytest process: report.<pid>
    if result is None:
        return {"ok": False, "seconds": round(seconds, 3), "error": "timed out"}, set()
    ok = result.returncode in (0, 1, 5)
    record: dict[str, Any] = {"ok": ok, "seconds": round(seconds, 3), "ran": len(ran)}
    if not ok:
        record["error"] = (result.stdout + result.stderr).strip()[-1500:]
    return record, ran


def _outcome_changes(before: SuiteRun | None, now: SuiteRun) -> dict[str, list[str]]:
    """Tests whose outcome the commit changed: what a selection had to run."""
    if before is None or before.timed_out or now.timed_out:
        return {"broke": [], "fixed": []}
    was = {test: result.outcome for test, result in before.results.items()}
    broke, fixed = [], []
    for test, result in sorted(now.results.items()):
        # A test the commit adds, failing at once, changed outcome too.
        if result.outcome == "failed" and was.get(test, "passed") == "passed":
            broke.append(test)
        elif result.outcome == "passed" and was.get(test) == "failed":
            fixed.append(test)
    return {"broke": broke, "fixed": fixed}


def _missed(changed: list[str], ran: set[str]) -> list[str]:
    from impacta.recording import covers

    return [test for test in changed if not any(covers(r, test) or r == test for r in ran)]


def _impacta_now(env: RepoEnv, truth: Any) -> Any:
    from impacta.engine import select

    started = time.perf_counter()
    selection = select(bench_config(env))
    seconds = time.perf_counter() - started
    outcome = evaluate("impacta", selection.nodeids, selection.needs_full_suite, truth, seconds)
    outcome.fallback_files = dict(selection.fallback_files)
    return outcome


def _drift(env: RepoEnv) -> dict[str, Any]:
    """Compare the map updated all along with one recorded from scratch now."""
    from impacta.store import CoverageMap

    config = bench_config(env)

    def snapshot() -> dict[tuple[str, str], int]:
        # Lines as one integer bit set per pair: a set of ints per pair does
        # not fit in memory for SQLAlchemy's 29,000 tests.
        with CoverageMap.open(config) as store:
            rows = store.connection.execute(
                "SELECT test.nodeid, file.path, lines.numbits FROM coverage "
                "JOIN test ON test.id = coverage.test_id JOIN file ON file.id = coverage.file_id "
                "JOIN lines ON lines.id = coverage.lines_id"
            )
            return {(str(t), str(f)): int.from_bytes(n, "little") for t, f, n in rows}

    def lines(bits: int) -> list[int]:
        return [i for i in range(bits.bit_length()) if bits >> i & 1]

    updated = snapshot()
    _record_full(env)
    fresh = snapshot()
    pairs = updated.keys() | fresh.keys()
    same = sum(1 for pair in pairs if updated.get(pair) == fresh.get(pair))
    missing = [pair for pair in fresh if pair not in updated]  # fresh knows, updated does not
    lines_missing = sum((fresh[p] & ~updated.get(p, 0)).bit_count() for p in fresh)
    lines_total = sum(bits.bit_count() for bits in fresh.values())
    examples = [
        {
            "test": test,
            "file": file,
            "lines": lines(fresh[(test, file)] & ~updated.get((test, file), 0))[:20],
        }
        for (test, file) in sorted(fresh)
        if fresh[(test, file)] & ~updated.get((test, file), 0)
    ][:20]
    return {
        "pairs": len(pairs),
        "identical_pairs": same,
        "pairs_only_fresh": len(missing),
        "lines_only_fresh": lines_missing,
        "lines_fresh": lines_total,
        "examples": examples,
    }


def run_chain(
    spec: RepoSpec,
    work_dir: Path,
    results_dir: Path,
    steps: int,
    mutants: int,
    seed: int,
    log: Callable[[str], None] = print,
) -> Path:
    """Benchmark one repository along its history; one JSON record per line."""
    path = results_dir / f"{spec.name}.jsonl"
    path.unlink(missing_ok=True)

    def emit(record: dict[str, Any]) -> None:
        with path.open("a", encoding="utf-8") as out:
            out.write(json.dumps(record, sort_keys=True) + "\n")

    env = prepare(spec, work_dir)
    history = _history(env, steps)
    if not history:
        return path
    # Older commits may not run with today's tools (a pytest internal they
    # import, a conftest layout): the chain starts at the first that does.
    while history:
        checkout(env.root, history[0].parent)
        try:
            start = _record_full(env)
        except CoverageRunError as exc:
            log(f"[{spec.name}] {history[0].parent[:10]} does not run, starting later: {exc}"[:600])
            history = history[1:]
            continue
        emit({"type": "start", "commit": history[0].parent, "map": start})
        break
    if not history:
        return path
    previous: SuiteRun | None = run_suite(env)
    testmon = (
        build_testmon(env) if not spec.skip_testmon else ToolBuild(False, 0.0, spec.skip_testmon)
    )
    if not testmon.ok:
        log(f"[{spec.name}] testmon could not build its map: {testmon}"[:1600])
    incremental = build_incremental(env)
    log(f"[{spec.name}] chain of {len(history)} commits from {history[0].parent[:10]}")
    for step, commit in enumerate(history, 1):
        checkout(env.root, commit.sha)
        try:
            update, impacta_ran = _update(env)
        except CoverageRunError as exc:
            if "timed out" in str(exc):
                # A run that hangs is a defect to look at, not a commit to skip.
                raise BenchError(f"{spec.name} step {step} {commit.sha[:10]}: {exc}") from exc
            # The suite does not even run at this commit: nothing to compare.
            log(f"[{spec.name}] step {step} {commit.sha[:10]} does not run: {exc}"[:600])
            emit({"type": "skipped", "step": step, "commit": commit.sha, "reason": str(exc)[:2000]})
            continue
        tm, testmon_ran = _testmon_update(env) if testmon.ok else ({"ok": False}, set())
        if "error" in tm:
            log(f"[{spec.name}] step {step}: testmon failed: {tm['error']}"[:1600])
        inc = update_incremental(env) if incremental.ok else ToolBuild(False, 0.0)
        baseline = run_suite(env)
        changes = _outcome_changes(previous, baseline)
        previous = baseline
        changed = changes["broke"] + changes["fixed"]
        log(
            f"[{spec.name}] step {step} {commit.sha[:10]}: impacta ran {update['ran']}"
            f" in {update['run_seconds']}s after {update['select_seconds']}s selecting"
            f" (full={update['full_suite']}, {update['action']}"
            f"{': ' + update['detail'] if update['action'] == 'kept' else ''}),"
            f" testmon ran {len(testmon_ran)} in {tm.get('seconds', '-')}s,"
            f" suite {len(baseline.results)} in {baseline.seconds:.1f}s,"
            f" broke {len(changes['broke'])}, fixed {len(changes['fixed'])},"
            f" missed {len(_missed(changed, impacta_ran))}/"
            f"{len(_missed(changed, testmon_ran)) if tm['ok'] else '-'}"
        )
        emit(
            {
                "type": "update",
                "step": step,
                "commit": commit.sha,
                "subject": commit.subject,
                "impacta": {**update, "missed": _missed(changed, impacta_ran)},
                "testmon": {**tm, "missed": _missed(changed, testmon_ran) if tm["ok"] else None},
                "incremental": {"ok": inc.ok, "seconds": round(inc.seconds, 3)},
                "full": {
                    "seconds": round(baseline.seconds, 3),
                    "tests": len(baseline.results),
                    "timed_out": baseline.timed_out,
                },
                "broke": changes["broke"],
                "fixed": changes["fixed"],
            }
        )
        if not commit.source_files or mutants <= 0:
            continue
        chosen = commit_mutants(env, commit, mutants, seed)
        if not chosen:
            continue
        checkout(env.root, commit.sha)
        for mutant in chosen:
            truth = ground_truth(env, commit, mutant, baseline.failing, baseline=baseline)
            if truth.status != "killed":
                emit({"type": "mutant", "step": step, "mutant": mutant.id, "status": truth.status})
                continue
            impacta = _impacta_now(env, truth)
            if not impacta.caught:
                log(
                    f"[{spec.name}] step {step}: Impacta missed {mutant.id}"
                    f" (killed by {sorted(truth.killers)[:5]}, error {impacta.error})"
                )
            others = {
                "testmon": select_with_testmon(env, ToolBuild(testmon.ok, 0.0), truth),
                "picked": select_with_picked(env, None, truth),
                "impacted": select_with_impacted(env, None, truth),
                "incremental": select_with_incremental(env, ToolBuild(incremental.ok, 0.0), truth),
            }
            emit(
                {
                    "type": "mutant",
                    "step": step,
                    "commit": commit.sha,
                    "mutant": mutant.id,
                    "status": truth.status,
                    "killers": sorted(truth.killers),
                    "impacta": _brief(impacta),
                    **{name: _brief(outcome) for name, outcome in others.items()},
                }
            )
        checkout(env.root, commit.sha)
    emit({"type": "drift", "commit": history[-1].sha, **_drift(env)})
    checkout(env.root, spec.ref)
    return path


def _brief(outcome: Any) -> dict[str, Any]:
    return {
        "caught": outcome.caught,
        "killers_missed": getattr(outcome, "killers_missed", 0),
        "selected_tests": outcome.selected_tests,
        "total_tests": outcome.total_tests,
        "selected_seconds": round(outcome.selected_seconds, 4),
        "total_seconds": round(outcome.total_seconds, 4),
        "full_suite": outcome.full_suite,
        "seconds": round(outcome.seconds, 4),
        "error": outcome.error,
        "fallback_files": getattr(outcome, "fallback_files", {}),
    }
