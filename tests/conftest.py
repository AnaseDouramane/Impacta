"""Shared pytest fixtures."""

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

from helpers import GitRepo, copy_sample_project

# Tests of the optional extras run only when the extra is installed
# (pip install -e ".[llm,mcp]"); without it they are left out, not failed.
collect_ignore = [
    folder
    for folder, modules in (("llm", ("httpx", "pydantic")), ("mcp", ("mcp", "anyio")))
    if any(importlib.util.find_spec(module) is None for module in modules)
]

FIXTURES_DIR = Path(__file__).parent / "fixtures"
SAMPLE_PROJECT_DIR = FIXTURES_DIR / "sample_project"


@pytest.fixture
def fixtures_dir() -> Path:
    """Directory holding static test data and sample projects."""
    return FIXTURES_DIR


@pytest.fixture
def sample_project(tmp_path: Path) -> Path:
    """A fresh, writable copy of the sample project with a known dependency graph."""
    return copy_sample_project(tmp_path / "sample_project")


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
