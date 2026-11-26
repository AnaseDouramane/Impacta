import subprocess
import sys

from typer.testing import CliRunner

from impacta import __version__
from impacta.cli import app

runner = CliRunner()


def test_version_flag() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"impacta {__version__}"


def test_short_version_flag() -> None:
    result = runner.invoke(app, ["-V"])
    assert result.exit_code == 0
    assert __version__ in result.output


def test_help_lists_tagline() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "Run only the tests your change affects." in result.output


def test_module_entrypoint() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "impacta", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert result.stdout.strip() == f"impacta {__version__}"


def test_verbosity_flags_are_accepted() -> None:
    assert runner.invoke(app, ["-vv", "--version"]).exit_code == 0
    assert runner.invoke(app, ["--quiet", "--version"]).exit_code == 0
