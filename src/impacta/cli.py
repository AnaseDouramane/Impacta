"""Command-line interface for Impacta."""

from typing import Annotated

import typer

from impacta import __version__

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
) -> None:
    """Run only the tests your change affects."""
