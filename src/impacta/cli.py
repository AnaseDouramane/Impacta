"""Command-line interface for Impacta."""

import difflib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Annotated

import typer
from rich.console import Console

from impacta import __version__
from impacta.cache import ImportCache
from impacta.config import Config, ConfigError, load_config
from impacta.discovery import discover_modules, module_for_path
from impacta.git import ChangedFile
from impacta.graph import DependencyGraph
from impacta.log import configure_logging
from impacta.select import select_tests

app = typer.Typer(
    name="impacta",
    help="Run only the tests your change affects.",
    no_args_is_help=True,
    add_completion=False,
)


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
    project: Annotated[
        Path, typer.Option("--project", "-p", help="Project directory.", show_default=False)
    ] = Path(),
    as_json: Annotated[bool, typer.Option("--json", help="Print machine-readable JSON.")] = False,
) -> None:
    """Show what a module imports, what depends on it and which tests reach it."""
    try:
        config = load_config(project)
    except ConfigError as exc:
        raise typer.BadParameter(str(exc)) from exc
    cache = ImportCache(config.store_path / "imports.json")
    dependency_graph = DependencyGraph.build(
        config.root, discover_modules(config.root, config.source_paths), cache.parse
    )
    cache.save()
    module = _resolve_target(target, config, dependency_graph)
    info = dependency_graph.modules[module]
    selection = select_tests(
        config, [ChangedFile(str(info.path), "modified")], graph=dependency_graph
    )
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
        module = module_for_path(PurePosixPath(path.as_posix()).as_posix(), config.source_paths)
    if module is None or module not in dependency_graph.modules:
        hint = difflib.get_close_matches(target, list(dependency_graph.modules), n=3)
        suggestion = f" Did you mean: {', '.join(hint)}?" if hint else ""
        raise typer.BadParameter(f"'{target}' is not a module of this project.{suggestion}")
    return module


def _print_report(report: Mapping[str, Sequence[str]]) -> None:
    console = Console(highlight=False)
    console.print(f"[bold]{report['module']}[/bold]  [dim]{report['path']}[/dim]\n")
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
            console.print(f"  {item}")
        if not items:
            console.print("  [dim]none[/dim]")
        console.print()
