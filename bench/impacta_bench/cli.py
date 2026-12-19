"""Command line entry point: ``python -m impacta_bench``."""

from __future__ import annotations

import argparse
import os
from collections.abc import Sequence
from pathlib import Path

from impacta_bench.manifest import SETS

BENCH_DIR = Path(__file__).resolve().parent.parent
# Outside this repository: a checkout inside it would pick up this project's pytest
# configuration whenever the benchmarked repository has none of its own.
DEFAULT_WORK_DIR = Path.home() / ".cache" / "impacta-bench"
DEFAULT_RESULTS_DIR = BENCH_DIR / "results"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="impacta_bench", description="Benchmark Impacta on real commit histories."
    )
    parser.add_argument("--work-dir", type=Path, default=DEFAULT_WORK_DIR)
    parser.add_argument("--results-dir", type=Path, default=DEFAULT_RESULTS_DIR)
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="Run the benchmark.")
    run.add_argument("--repo", action="append", help="Only these repositories (repeatable).")
    run.add_argument(
        "--set",
        dest="which",
        choices=SETS,
        default="development",
        help="Which repositories: the development set (default), the held-out set, or all.",
    )
    run.add_argument("--commits", type=int, default=8, help="Commits sampled per repository.")
    run.add_argument("--mutants", type=int, default=3, help="Single-line mutants per commit.")
    run.add_argument(
        "--multi", type=int, default=0, help="Multi-line mutants per commit, besides those."
    )
    run.add_argument("--multi-size", type=int, default=3, help="Lines changed by each one.")
    run.add_argument(
        "--fixes", type=int, default=0, help="Real bug fixes undone per repository, besides those."
    )
    run.add_argument(
        "--scope",
        choices=("source", "tests", "data"),
        default="source",
        help="Where the mutants go: the source (default), test code outside the tests, "
        "or data files the tests read.",
    )
    run.add_argument(
        "--tools",
        choices=("all", "testmon", "none"),
        default="all",
        help="Which other tools to compare (fewer saves a full run each on long suites).",
    )
    run.add_argument(
        "--map-age",
        type=int,
        default=0,
        help="Record the map this many commits before the base, as an older map would be.",
    )
    run.add_argument("--seed", type=int, default=0)
    run.add_argument("--jobs", type=int, default=1, help="Repositories benchmarked in parallel.")
    run.add_argument("--llm-provider", help="Also score Impacta with this model provider.")
    run.add_argument("--llm-model", help="Model for --llm-provider.")

    replay = commands.add_parser(
        "replay", help="Score the current Impacta on changes an earlier run benchmarked."
    )
    replay.add_argument("source", type=Path, help="Results directory with the ground truth.")
    replay.add_argument("--repo", action="append", help="Only these repositories (repeatable).")
    replay.add_argument("--out", type=Path, required=True, help="Where to write the scores.")

    compare = commands.add_parser(
        "compare", help="Score every tool on the changes earlier held-out rounds measured."
    )
    compare.add_argument(
        "sources",
        nargs="+",
        help="SCENARIO=DIR pairs, e.g. source=bench/results-heldout-2.",
    )
    compare.add_argument("--repo", action="append", help="Only these repositories (repeatable).")
    compare.add_argument("--out", type=Path, required=True, help="Where to write the scores.")

    chain = commands.add_parser(
        "chain", help="Follow real history with a map updated by every run, never rebuilt."
    )
    chain.add_argument("--repo", action="append", help="Only these repositories (repeatable).")
    chain.add_argument("--set", dest="which", choices=SETS, default="held-out")
    chain.add_argument("--steps", type=int, default=20, help="Commits to follow.")
    chain.add_argument("--mutants", type=int, default=2, help="Mutants after each commit.")
    chain.add_argument("--seed", type=int, default=1)

    commands.add_parser("report", help="Summarize results into a report.")
    history = commands.add_parser(
        "history-report", help="Summarize chain results (and stress.json) as Markdown."
    )
    history.add_argument("results", type=Path)
    stress = commands.add_parser("stress", help="Scale test on a generated project.")
    stress.add_argument("--tests", type=int, default=100_000)
    stress.add_argument("--out", type=Path, required=True, help="Where to write stress.json.")
    llm_eval = commands.add_parser("llm-eval", help="Score a model on untraced changes.")
    llm_eval.add_argument("--provider", default="openrouter")
    llm_eval.add_argument("--model", help="Model to evaluate; omit for the no-model baseline.")
    analyze = commands.add_parser("analyze", help="Explain why selections missed bugs.")
    analyze.add_argument("--repo", action="append", help="Only these repositories (repeatable).")
    return parser


def _limit_memory() -> None:
    """Cap every process the benchmark starts (they inherit it) at BENCH_MEMORY_GB.

    A tool that runs out of memory then fails on its own, and says so, instead
    of taking the CI machine and its logs down with it.
    """
    gigabytes = os.environ.get("BENCH_MEMORY_GB")
    if not gigabytes:
        return
    try:
        import resource
    except ImportError:  # Windows
        return
    limit = int(float(gigabytes) * 1024**3)
    resource.setrlimit(resource.RLIMIT_AS, (limit, limit))


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    _limit_memory()
    args.work_dir.mkdir(parents=True, exist_ok=True)
    args.results_dir.mkdir(parents=True, exist_ok=True)
    if args.command == "run":
        from impacta_bench.manifest import load_manifest, select_specs
        from impacta_bench.orchestrate import run_many

        specs = select_specs(load_manifest(), args.repo, args.which)
        llm = (args.llm_provider, args.llm_model) if args.llm_provider and args.llm_model else None
        paths = run_many(
            specs,
            args.work_dir,
            args.results_dir,
            args.commits,
            args.mutants,
            args.seed,
            args.jobs,
            llm=llm,
            multi=args.multi,
            multi_size=args.multi_size,
            fixes=args.fixes,
            scope=args.scope,
            map_age=args.map_age,
            compare=args.tools,
        )
        for path in paths:
            print(f"results: {path}")
        return 0
    if args.command == "replay":
        from impacta_bench.env import prepare
        from impacta_bench.manifest import load_manifest
        from impacta_bench.replay import records, replay, write

        by_name = {spec.name: spec for spec in load_manifest()}
        args.out.mkdir(parents=True, exist_ok=True)
        for source in sorted(args.source.glob("*.jsonl")):
            name = source.stem
            if name not in by_name or (args.repo and name not in args.repo):
                continue
            rows = replay(prepare(by_name[name], args.work_dir), list(records(source)))
            target = args.out / source.name
            target.unlink(missing_ok=True)
            write(target, rows)
            caught = sum(r.caught_now for r in rows)
            same = sum(r.same_selection for r in rows)
            print(f"[{name}] {caught}/{len(rows)} caught, {same} identical selections")
        return 0
    if args.command == "compare":
        from impacta_bench.compare import compare as compare_tools
        from impacta_bench.env import prepare
        from impacta_bench.manifest import load_manifest
        from impacta_bench.replay import records

        named = {spec.name: spec for spec in load_manifest()}
        args.out.mkdir(parents=True, exist_ok=True)
        for pair in args.sources:
            scenario, _, directory = pair.partition("=")
            for source in sorted(Path(directory).glob("*.jsonl")):
                name = source.stem
                if name not in named or (args.repo and name not in args.repo):
                    continue
                count = compare_tools(
                    prepare(named[name], args.work_dir),
                    list(records(source)),
                    scenario,
                    args.out / f"{scenario}-{name}.jsonl",
                )
                print(f"[{name}] {scenario}: {count} scored")
        return 0
    if args.command == "history-report":
        from impacta_bench.history_report import render

        print(render(args.results))
        return 0
    if args.command == "stress":
        import json
        import tempfile

        from impacta_bench.stress import run_stress

        with tempfile.TemporaryDirectory(prefix="impacta-stress-") as tmp:
            result = run_stress(Path(tmp), args.tests)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps(result, indent=2))
        return 0
    if args.command == "chain":
        from impacta_bench.chain import run_chain
        from impacta_bench.manifest import load_manifest, select_specs

        for spec in select_specs(load_manifest(), args.repo, args.which):
            path = run_chain(
                spec, args.work_dir, args.results_dir, args.steps, args.mutants, args.seed
            )
            print(f"results: {path}")
        return 0
    if args.command == "llm-eval":
        from impacta.llm.client import make_client
        from impacta_bench.llm_eval import evaluate, format_results

        client = make_client(args.provider, args.model) if args.model else None
        print(format_results(evaluate(client)))
        return 0
    if args.command == "analyze":
        from impacta_bench.env import prepare
        from impacta_bench.manifest import load_manifest, select_specs
        from impacta_bench.misses import annotate_file
        from impacta_bench.orchestrate import results_path

        for spec in select_specs(load_manifest(), args.repo):
            path = results_path(args.results_dir, spec)
            if path.exists():
                misses = annotate_file(path, prepare(spec, args.work_dir))
                print(f"[{spec.name}] {misses} missed selection(s) explained")
        return 0

    import json

    from impacta_bench.report import write_report
    from impacta_bench.summary import write_summary

    summary_path = write_summary(args.results_dir)
    print(f"summary: {summary_path}")
    report = write_report(json.loads(summary_path.read_text()), args.results_dir)
    print(f"report: {report}")
    return 0
