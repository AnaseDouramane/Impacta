"""Shared pytest fixtures."""

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from helpers import GitRepo

FIXTURES_DIR = Path(__file__).parent / "fixtures"
SAMPLE_PROJECT_DIR = FIXTURES_DIR / "sample_project"


@pytest.fixture
def fixtures_dir() -> Path:
    """Directory holding static test data and sample projects."""
    return FIXTURES_DIR


@pytest.fixture
def sample_project(tmp_path: Path) -> Path:
    """A fresh, writable copy of the sample project with a known dependency graph."""
    destination = tmp_path / "sample_project"
    shutil.copytree(
        SAMPLE_PROJECT_DIR,
        destination,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"),
    )
    return destination


@pytest.fixture
def expected_graph() -> dict[str, Any]:
    """Ground truth for the sample project's internal imports and test reach."""
    data: dict[str, Any] = json.loads((SAMPLE_PROJECT_DIR / "expected_graph.json").read_text())
    return data


@pytest.fixture
def git_repo(tmp_path: Path) -> GitRepo:
    """An empty git repository in a temporary directory."""
    root = tmp_path / "repo"
    root.mkdir()
    return GitRepo(root)
