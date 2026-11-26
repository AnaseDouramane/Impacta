"""Sanity checks for the sample project fixture used across the test suite."""

import subprocess
import sys
from pathlib import Path
from typing import Any


def _module_path(project: Path, module: str) -> Path:
    base = project / "src" / Path(*module.split("."))
    package_init = base / "__init__.py"
    return package_init if package_init.exists() else base.with_suffix(".py")


def test_sample_project_suite_passes(sample_project: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=sample_project,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "11 passed" in result.stdout


def test_every_module_in_graph_exists(sample_project: Path, expected_graph: dict[str, Any]) -> None:
    for module in expected_graph["modules"]:
        assert _module_path(sample_project, module).exists(), module


def test_every_test_file_in_graph_exists(
    sample_project: Path, expected_graph: dict[str, Any]
) -> None:
    for test_file in expected_graph["tests"]:
        assert (sample_project / test_file).is_file(), test_file


def test_graph_edges_point_to_known_modules(expected_graph: dict[str, Any]) -> None:
    known = set(expected_graph["modules"])
    for module, imports in expected_graph["modules"].items():
        assert set(imports) <= known, module
    for test_file, reached in expected_graph["tests"].items():
        assert set(reached) <= known, test_file


def test_sample_project_copy_is_isolated(sample_project: Path, fixtures_dir: Path) -> None:
    assert sample_project != fixtures_dir / "sample_project"
    (sample_project / "scratch.txt").write_text("temporary")
    assert not (fixtures_dir / "sample_project" / "scratch.txt").exists()
