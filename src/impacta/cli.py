"""Command-line interface for Impacta."""

import difflib
import json
import os
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from pathlib import Path, PurePosixPath
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.markup import escape
from typer.core import TyperGroup

from impacta import __version__
from impacta.baseline import stat_all
from impacta.config import Config, ConfigError, load_config
from impacta.engine import EngineSelection
from impacta.engine import select as select_affected
from impacta.errors import UserError
from impacta.git import ChangedFile, GitError
from impacta.graph import DependencyGraph
from impacta.languages import language_for
from impacta.log import configure_logging
from impacta.recording import finish_run, start_build
from impacta.results import CoverageRunError
from impacta.runs import run_selection, settle
from impacta.select import select_tests
from impacta.status import map_status
from impacta.store import CoverageMap


class _Commands(TyperGroup):
    """Impacta's commands, which show a problem the user can fix as a plain message."""

    def invoke(self, ctx: Any) -> Any:
        try:
            return super().invoke(ctx)
        except UserError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(2) from exc  # 1 says that tests failed


app = typer.Typer(
    name="impacta",
    cls=_Commands,
    help="Run only the tests your change affects.",
    no_args_is_help=True,
    add_completion=False,
)


map_app = typer.Typer(help="Build and inspect the coverage map.", no_args_is_help=True)
app.add_typer(map_app, name="map")
ci_app = typer.Typer(help="Run Impacta in a CI pipeline.", no_args_is_help=True)
app.add_typer(ci_app, name="ci")

ProjectOption = Annotated[
    Path, typer.Option("--project", "-p", help="Project directory.", show_default=False)
]

PythonOption = Annotated[
    str | None,
    typer.Option(
        "--python",
        "--runner",
        help="The Python interpreter that runs the tests.",
        show_default=False,
    ),
]


def _load(project: Path) -> Config:
    try:
        return load_config(project)
    except ConfigError as exc:
        raise typer.BadParameter(str(exc)) from exc


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"impacta {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            help="Show the version and exit.",
            callback=_version_callback,
            is_eager=True,
        ),
    ] = False,
    verbose: Annotated[
        int,
        typer.Option("--verbose", "-v", count=True, help="Show more output (-vv for debug)."),
    ] = 0,
    quiet: Annotated[
        bool,
        typer.Option("--quiet", "-q", help="Only show errors."),
    ] = False,
) -> None:
    """Run only the tests your change affects."""
    configure_logging(verbose, quiet=quiet)


@app.command()
def graph(
    target: Annotated[str, typer.Argument(help="Module name (shop.money) or file path.")],
    project: ProjectOption = Path(),
    as_json: Annotated[bool, typer.Option("--json", help="Print machine-readable JSON.")] = False,
) -> None:
    """Show what a module imports, what depends on it and which tests reach it."""
    config = _load(project)
    analysis = language_for(config).analyze(config)
    dependency_graph = analysis.graph
    analysis.save()
    module = _resolve_target(target, config, dependency_graph)
    info = dependency_graph.modules[module]
    selection = select_tests(config, [ChangedFile(str(info.path), "modified")], analysis=analysis)
    report = {
        "module": module,
        "path": str(info.path),
        "imports": sorted(dependency_graph.imports_of(module)),
        "type_checking_imports": sorted(dependency_graph.type_checking_imports.get(module, ())),
        "imported_by": sorted(dependency_graph.dependents_of(module)),
        "affected": sorted(selection.affected_modules - {module}),
        "tests": selection.paths,
    }
    if as_json:
        typer.echo(json.dumps(report, indent=2))
        return
    _print_report(report)


def _resolve_target(target: str, config: Config, dependency_graph: DependencyGraph) -> str:
    module: str | None = target
    if target.endswith(".py") or "/" in target or "\\" in target:
        path = Path(target)
        if path.is_absolute() or (Path.cwd() / path).exists():
            path = (Path.cwd() / path).resolve()
            if path.is_relative_to(config.root):
                path = path.relative_to(config.root)
        module = language_for(config).module_for_path(
            PurePosixPath(path.as_posix()).as_posix(), config
        )
    if module is None or module not in dependency_graph.modules:
        hint = difflib.get_close_matches(target, list(dependency_graph.modules), n=3)
        suggestion = f" Did you mean: {', '.join(hint)}?" if hint else ""
        raise typer.BadParameter(f"'{target}' is not a module of this project.{suggestion}")
    return module


def _print_report(report: Mapping[str, Sequence[str]]) -> None:
    console = Console(highlight=False)
    console.print(
        f"[bold]{escape(str(report['module']))}[/bold]  [dim]{escape(str(report['path']))}[/dim]\n"
    )
    sections = [
        ("Imports", "imports"),
        ("Imports for type checking only", "type_checking_imports"),
        ("Imported by", "imported_by"),
        ("Also affected when it changes", "affected"),
        ("Tests that reach it", "tests"),
    ]
    for title, key in sections:
        items = report[key]
        if not items and key == "type_checking_imports":
            continue
        console.print(f"[bold]{title}[/bold] ({len(items)})")
        for item in items:
            console.print(f"  {escape(item)}")
        if not items:
            console.print("  [dim]none[/dim]")
        console.print()


@map_app.command(
    "build", context_settings={"allow_extra_args": True, "ignore_unknown_options": True}
)
def map_build(
    ctx: typer.Context,
    project: ProjectOption = Path(),
    python: PythonOption = None,
) -> None:
    """Run the whole test suite and record which lines each test executes.

    Extra arguments are passed to pytest, e.g. ``impacta map build -- -n 4``.
    """
    config = _load(project)
    console = Console(highlight=False)
    started = time.perf_counter()
    language = language_for(config)
    start = start_build(config)
    try:
        run = language.run_with_coverage(config, runner=python, args=ctx.args)
    except CoverageRunError as exc:
        console.print(f"[red]Could not run the tests.[/red]\n{escape(str(exc))}")
        raise typer.Exit(1) from exc
    recorded = finish_run(
        config,
        start,
        run.results,
        language.read_coverage(run, config),
        collection=run.collection,
        whole_suite=True,
        runner=python,
        complete=language.runs_whole_suite(ctx.args),
    )
    if recorded.action == "kept":
        console.print(f"[red]The map was not rebuilt: {escape(recorded.detail)}.[/red]")
        raise typer.Exit(1)
    with CoverageMap.open(config) as store:
        stats = store.stats()
    failed = sum(result.outcome == "failed" for result in run.results.values())
    elapsed = time.perf_counter() - started
    console.print(
        f"Coverage map built: [bold]{stats.tests}[/bold] tests, "
        f"[bold]{stats.files}[/bold] files in {elapsed:.1f}s."
    )
    if failed:
        console.print(
            f"[yellow]{failed} test(s) failed; their coverage is still recorded.[/yellow]"
        )


@map_app.command("status")
def map_status_command(
    project: ProjectOption = Path(),
    as_json: Annotated[bool, typer.Option("--json", help="Print machine-readable JSON.")] = False,
) -> None:
    """Show how fresh the coverage map is."""
    config = _load(project)
    with CoverageMap.open(config) as store:
        status = map_status(store, config.root)
    if as_json:
        typer.echo(json.dumps({**asdict(status), "usable": status.usable}, indent=2))
        return
    console = Console(highlight=False)
    if not status.exists:
        console.print("No coverage map yet. Run [bold]impacta map build[/bold].")
        raise typer.Exit(1)
    commit = (status.commit or "unknown")[:12]
    console.print(f"Map: {status.tests} tests, {status.files} files, updated {status.built_at}")
    if status.commit and status.diverged:
        console.print(
            f"Updated on {commit}, another branch: changes are still compared by content."
        )
    elif status.commit and status.commits_behind is not None:
        console.print(f"Updated on {commit}, {status.commits_behind} commit(s) behind HEAD.")
    for title, items in (
        ("Changed since the map was built", status.modified_files),
        ("Deleted since the map was built", status.missing_files),
    ):
        if items:
            console.print(f"{title} ({len(items)}): {escape(', '.join(items[:10]))}")
    if status.pending:
        console.print(f"Tests owed a run (failing, or skipped after a change): {status.pending}")
    verdict = "[green]usable[/green]" if status.usable else "[red]rebuild recommended[/red]"
    console.print(f"Line-level selection: {verdict}")


BaseOption = Annotated[
    str | None,
    typer.Option(
        "--base",
        "-b",
        help="Only count changes since this git ref. Default: every change since the "
        "coverage map was last updated, committed or not.",
        show_default=False,
    ),
]


BudgetOption = Annotated[
    float | None,
    typer.Option(
        "--budget", help="Time budget in seconds; keeps the riskiest tests that fit.", min=0
    ),
]


LLMOption = Annotated[
    bool | None,
    typer.Option(
        "--llm/--no-llm",
        help="Ask the configured model about changes nothing else can trace.",
        show_default=False,
    ),
]
OfflineOption = Annotated[
    bool, typer.Option("--offline", help="Never call a model, whatever the config says.")
]


def _select_or_exit(
    config: Config,
    base: str | None,
    budget: float | None = None,
    llm: bool | None = None,
    offline: bool = False,
    runner: str | None = None,
) -> EngineSelection:
    from impacta.llm.setup import llm_from_config

    setup = llm_from_config(config, enabled=llm, offline=offline)
    try:
        return select_affected(
            config,
            base=base,
            budget_seconds=budget,
            llm=setup.client,
            llm_prices=setup.prices,
            llm_note=setup.note if (llm or config.llm.enabled) else None,
            runner=runner,
        )
    except GitError as exc:
        raise typer.BadParameter(str(exc)) from exc


@app.command()
def select(
    project: ProjectOption = Path(),
    base: BaseOption = None,
    budget: BudgetOption = None,
    llm: LLMOption = None,
    offline: OfflineOption = False,
    python: PythonOption = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print machine-readable JSON.")] = False,
    paths_only: Annotated[
        bool, typer.Option("--paths-only", help="Print only node ids, one per line.")
    ] = False,
) -> None:
    """List the tests affected by changes since --base, and why."""
    config = _load(project)
    selection = _select_or_exit(config, base, budget, llm, offline, runner=python)
    if as_json:
        typer.echo(json.dumps(selection.to_dict(), indent=2))
        return
    if paths_only:
        if selection.warning:
            typer.echo(f"Warning: {selection.warning}", err=True)
        for nodeid in [] if selection.needs_full_suite else selection.nodeids:
            typer.echo(nodeid)
        return
    _print_selection(selection)


def _print_selection(selection: EngineSelection) -> None:
    console = Console(highlight=False, soft_wrap=True)
    console.print(
        f"[bold]{len(selection.changed_files)}[/bold] changed file(s) since {selection.since}, "
        f"strategy: {selection.strategy}"
    )
    if selection.needs_full_suite:
        console.print("[yellow]Run the full suite:[/yellow]")
        for reason in selection.full_suite_reasons:
            console.print(f"  {escape(reason)}")
        return
    if not selection.tests:
        console.print("No tests affected.")
    else:
        console.print(f"[bold]{len(selection.tests)}[/bold] test(s) to run:")
        flaky = set(selection.flaky_tests)
        for test in selection.tests:
            marker = " [yellow](flaky)[/yellow]" if test.path in flaky else ""
            console.print(
                f"  {escape(test.path)}{marker}  [dim]{escape('; '.join(test.reasons))}[/dim]"
            )
    if selection.warning:
        console.print(f"[yellow]Warning: {escape(selection.warning)}[/yellow]")
    if selection.untraced_changes:
        console.print(
            f"[yellow]Not traced (nothing refers to them): "
            f"{escape(', '.join(selection.untraced_changes))}[/yellow]"
        )
    if selection.llm and "skipped" in selection.llm:
        console.print(f"[dim]Model layer skipped: {selection.llm['skipped']}[/dim]")
    elif selection.llm:
        added = selection.llm.get("added") or {}
        console.print(
            f"[dim]Model {selection.llm['model']} added {len(added)} test(s)"  # type: ignore[arg-type]
            f"{' (cached)' if selection.llm.get('cached') else ''}.[/dim]"
        )
    if selection.ignored_files:
        console.print(f"[dim]Ignored by config: {escape(', '.join(selection.ignored_files))}[/dim]")
    if selection.dropped_by_budget:
        console.print(
            f"[yellow]{len(selection.dropped_by_budget)} lower-risk test(s) left out to fit "
            f"the budget (about {selection.estimated_seconds:.1f}s kept).[/yellow]"
        )


@app.command(context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def run(
    ctx: typer.Context,
    project: ProjectOption = Path(),
    base: BaseOption = None,
    budget: BudgetOption = None,
    llm: LLMOption = None,
    offline: OfflineOption = False,
    python: PythonOption = None,
) -> None:
    """Run the affected tests and keep the coverage map up to date.

    Extra arguments are passed to pytest, e.g. ``impacta run -- -x``.
    """
    config = _load(project)
    console = Console(highlight=False, soft_wrap=True)
    selection = _select_or_exit(config, base, budget, llm, offline, runner=python or sys.executable)
    if not settle(selection):
        console.print(f"No tests affected by changes since {selection.since}.")
        if selection.warning:
            console.print(f"[yellow]But {escape(selection.warning)}[/yellow]")
        return
    tests = [] if selection.needs_full_suite else selection.nodeids
    label = "the full suite" if selection.needs_full_suite else f"{len(tests)} test(s)"
    console.print(f"Running {label} ({selection.strategy}, since {selection.since})")
    try:
        report = run_selection(config, selection, python=python, pytest_args=ctx.args)
    except CoverageRunError as exc:
        console.print(f"[red]Could not run the tests.[/red]\n{escape(str(exc))}")
        raise typer.Exit(2) from exc
    typer.echo(report.output.rstrip())
    if report.map_note:
        console.print(f"[yellow]impacta: {escape(report.map_note)}[/yellow]")
    raise typer.Exit(report.exit_code)


@app.command(context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def watch(
    ctx: typer.Context,
    project: ProjectOption = Path(),
    python: Annotated[
        str | None,
        typer.Option("--python", help="The Python interpreter that runs the tests."),
    ] = None,
    interval: Annotated[
        float, typer.Option("--interval", help="Seconds between looks for changes.", min=0.05)
    ] = 0.4,
    clear: Annotated[
        bool, typer.Option("--clear/--no-clear", help="Clear the screen before each run.")
    ] = True,
) -> None:
    """Run the affected tests every time a file changes, until Ctrl+C.

    Each run is ``pytest --impacta``: the first records the coverage map if
    there is none, and every run keeps it up to date. Extra arguments go to
    pytest, e.g. ``impacta watch -- -x -n 4``.
    """
    config = _load(project)
    if config.language != "python":
        typer.echo("impacta watch runs pytest; for other languages use impacta run.", err=True)
        raise typer.Exit(2)
    command = [python or sys.executable, "-m", "pytest", "--impacta", *ctx.args]
    skip = (config.store_dir,)
    console = Console(highlight=False)

    def run() -> None:
        if clear:
            console.clear()
        subprocess.run(command, cwd=config.root, check=False)
        console.print("[dim]impacta: watching for changes (Ctrl+C to stop)[/dim]")

    def look() -> dict[str, tuple[int, int]]:
        return stat_all(config.root, skip=skip, outside=config.outside_paths, extra=extra)

    extra = _followed_files(config)
    seen = look()
    run()
    after = look()
    try:
        while True:
            if not _edited_during_run(seen, after):
                extra = _followed_files(config)  # the run may have found more of them
                seen = look() | after
                time.sleep(interval)
            now = look()
            if now == seen:
                continue
            # Let a burst of saves (an editor, a formatter, a git checkout) settle.
            while True:
                time.sleep(min(interval, 0.2))
                settled = look()
                if settled == now:
                    break
                now = settled
            seen = now
            run()
            after = look()
    except KeyboardInterrupt:
        console.print()


def _followed_files(config: Config) -> list[str]:
    """The files git ignores that the map says the tests depend on."""
    if not config.map_path.is_file():
        return []
    with CoverageMap.open(config) as store:
        return store.extra_files()


def _edited_during_run(
    before: Mapping[str, tuple[int, int]], after: Mapping[str, tuple[int, int]]
) -> bool:
    """Whether someone edited code while the tests ran.

    Tests may write files of their own into the project; counting those would
    rerun forever. An edit to a file that was there, or a new Python file,
    is someone's work.
    """
    for path, stat in after.items():
        if path in before and before[path] != stat:
            return True
        if path not in before and path.endswith(".py"):
            return True
    return any(path not in after for path in before)


@app.command()
def mcp(project: ProjectOption = Path()) -> None:
    """Start the MCP server on stdio, for coding agents.

    Needs the ``mcp`` extra; without it, this command prints how to install it.
    """
    config = _load(project)
    try:
        from impacta.mcp_server import create_server
    except ImportError as exc:
        typer.echo(
            "The MCP server needs an extra: pip install "
            '"impacta[mcp] @ git+https://github.com/AnaseDouramane/Impacta.git"',
            err=True,
        )
        raise typer.Exit(1) from exc
    create_server(config.root).run("stdio")


@ci_app.command("run", context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def ci_run(
    ctx: typer.Context,
    project: ProjectOption = Path(),
    base: Annotated[
        str,
        typer.Option(
            "--base",
            "-b",
            help="Git ref to compare against; 'auto' uses the pull request's merge base.",
        ),
    ] = "auto",
    mode: Annotated[
        str,
        typer.Option(help="selected, full, or auto: selected on pull requests, full elsewhere."),
    ] = "auto",
    comment_file: Annotated[
        Path | None,
        typer.Option(help="Write a pull request comment, in Markdown, to this file."),
    ] = None,
    shard: Annotated[int, typer.Option(help="This job's shard, from 1 to --shards.", min=1)] = 1,
    shards: Annotated[int, typer.Option(help="Number of parallel jobs to split into.", min=1)] = 1,
) -> None:
    """Run the tests affected by changes since --base, as a CI step.

    Extra arguments go to pytest. The exit code is pytest's.
    """
    from impacta.ci import run_ci
    from impacta.ci_report import render_comment, write_step_summary

    config = _load(project)
    try:
        result = run_ci(
            config, base, mode=mode, pytest_args=ctx.args, shard_index=shard, shards=shards
        )
    except (ValueError, GitError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    for note in result.notes:
        typer.echo(f"impacta: {note}")
    if result.report:
        typer.echo(result.report.output.rstrip())
    if comment_file is not None:
        comment_file.write_text(render_comment(config, result), encoding="utf-8")
    write_step_summary(config, result, os.environ.get("GITHUB_STEP_SUMMARY"))
    raise typer.Exit(result.exit_code)


@app.command()
def stats(
    project: ProjectOption = Path(),
    as_json: Annotated[bool, typer.Option("--json", help="Print machine-readable JSON.")] = False,
) -> None:
    """Show how much test time selection has saved so far."""
    from impacta.savings import summarize_savings

    config = _load(project)
    with CoverageMap.open(config) as store:
        summary = summarize_savings(store)
    if as_json:
        typer.echo(json.dumps({**asdict(summary), "share_saved": summary.share_saved}, indent=2))
        return
    console = Console(highlight=False)
    if not summary.runs:
        console.print("No runs recorded yet. Use [bold]impacta run[/bold].")
        return
    console.print(
        f"{summary.runs} run(s), {summary.selected_runs} with selection: "
        f"{summary.tests_run} tests run, {summary.tests_skipped} skipped."
    )
    console.print(
        f"Time saved: [bold]{summary.seconds_saved:.1f}s[/bold] "
        f"({summary.share_saved:.0%} of what running everything would have taken); "
        f"median share of the suite run: {summary.median_share:.0%}."
    )


@app.command("check-order")
def check_order_command(
    tests: Annotated[
        list[str] | None,
        typer.Argument(
            help="Tests to check. Default: those that passed and failed on the same code."
        ),
    ] = None,
    project: ProjectOption = Path(),
    python: Annotated[
        str | None,
        typer.Option("--python", help="The Python interpreter that runs the tests."),
    ] = None,
) -> None:
    """Find the test another test depends on, and run them together from now on.

    A test that passes or fails only after some other test (state one leaves
    behind) is run again with halves of the tests before it until the one it
    depends on is left.
    """
    from impacta.order import check_order, collection_order, runner_for

    config = _load(project)
    console = Console(highlight=False)
    if not tests:
        with CoverageMap.open(config) as store:
            tests = sorted(store.flaky_tests())
        if not tests:
            console.print("No test has both passed and failed on the same code. Name one to check.")
            return
    order = collection_order(config, python)
    run = runner_for(config, python)
    found = 0
    for test in tests:
        before = order[: order.index(test)] if test in order else []
        console.print(f"Checking {escape(test)} against the {len(before)} test(s) before it...")
        report = check_order(test, before, run)
        if report.depends_on is not None:
            with CoverageMap.open(config) as store:
                store.add_coupling(report.depends_on, test)
            found += 1
        console.print(f"  {escape(report.describe())}  [dim]({report.runs} runs)[/dim]")
    if found:
        console.print(f"[bold]{found}[/bold] pair(s) recorded: selecting either test runs both.")
