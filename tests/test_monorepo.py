"""A project inside a monorepo: a package directory with siblings it imports."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from helpers import GitRepo
from impacta.config import load_config, local_packages


def _env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith(("IMPACTA_", "PYTEST_XDIST"))}


@pytest.fixture
def mono(git_repo: GitRepo) -> GitRepo:
    """packages/core (a library) and packages/app, whose tests use both."""
    git_repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    git_repo.write(
        "packages/core/src/core/__init__.py",
        "def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    return a * b\n",
    )
    git_repo.write(
        "packages/app/pyproject.toml",
        "[project]\nname = 'app'\nversion = '0'\n\n"
        "[tool.pytest.ini_options]\ntestpaths = ['tests']\n"
        "pythonpath = ['src', '../core/src']\n\n"
        # As found for a sibling installed in editable mode (see local_packages).
        "[tool.impacta]\nsource-paths = ['src', '../core/src']\n",
    )
    git_repo.write(
        "packages/app/src/app/__init__.py",
        "from core import mul\n\n\ndef area(w, h):\n    return mul(w, h)\n\n\n"
        "def double(x):\n    return x * 2\n",
    )
    git_repo.write(
        "packages/app/tests/test_app.py",
        "from app import area, double\n\n\n"
        "def test_area():\n    assert area(2, 3) == 6\n\n\n"
        "def test_double():\n    assert double(2) == 4\n",
    )
    git_repo.commit("monorepo")
    return git_repo


def _pytest(root: Path, *args: str) -> str:
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args]
    return subprocess.run(
        command, cwd=root, capture_output=True, text=True, env=_env(), check=False
    ).stdout


def _select(root: Path, *args: str) -> str:
    command = [sys.executable, "-m", "impacta", "select", *args]
    out = subprocess.run(command, cwd=root, capture_output=True, text=True, env=_env())
    return " ".join(out.stdout.split())


def test_a_change_in_a_sibling_package_selects_the_tests_using_it(mono: GitRepo) -> None:
    app = mono.root / "packages/app"
    assert "2 passed" in _pytest(app, "--impacta")
    core = mono.root / "packages/core/src/core/__init__.py"
    core.write_text(core.read_text().replace("a * b", "a * b * 1"))
    assert "tests/test_app.py::test_area runs ../core/src/core/__init__.py:6" in _select(app)
    assert "1 passed, 1 deselected" in _pytest(app, "--impacta")
    # Code of the sibling no test of this package runs selects nothing.
    core.write_text(core.read_text().replace("a + b", "b + a"))
    assert "No tests affected" in _select(app)


def test_git_base_paths_are_rooted_on_the_package(mono: GitRepo) -> None:
    app = mono.root / "packages/app"
    assert "2 passed" in _pytest(app, "--impacta")
    own = app / "src/app/__init__.py"
    own.write_text(own.read_text().replace("x * 2", "x * 2 * 1"))
    core = mono.root / "packages/core/src/core/__init__.py"
    core.write_text(core.read_text().replace("a * b", "a * b * 1"))
    mono.commit("both")
    found = _select(app, "--base", "HEAD~1")
    assert "tests/test_app.py::test_double runs src/app/__init__.py:9" in found
    assert "tests/test_app.py::test_area runs ../core/src/core/__init__.py:6" in found


class _Dist:
    def __init__(self, name: str, url: dict[str, object] | None) -> None:
        self.metadata = {"Name": name}
        self._url = url

    def read_text(self, name: str) -> str | None:
        return json.dumps(self._url) if self._url is not None else None


def test_local_packages_are_editable_installs_beyond_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib.metadata

    app, core, lib = tmp_path / "app", tmp_path / "core", tmp_path / "lib"
    for folder in (app, core / "src", lib):
        folder.mkdir(parents=True)
    dists = [
        _Dist("core", {"url": core.as_uri(), "dir_info": {"editable": True}}),
        _Dist("lib", {"url": lib.as_uri(), "dir_info": {"editable": True}}),
        _Dist("app", {"url": app.as_uri(), "dir_info": {"editable": True}}),  # itself
        _Dist("copied", {"url": lib.as_uri(), "dir_info": {}}),  # not editable
        _Dist("pypi", None),
    ]
    monkeypatch.setattr(importlib.metadata, "distributions", lambda: dists)
    assert local_packages(app) == ["../core/src", "../lib"]
    assert load_config(app).source_paths == (".", "../core/src", "../lib")


def test_test_files_outside_the_test_paths_are_not_this_suites(mono: GitRepo) -> None:
    # Another package's tests are not run from here: they may not even import side by side.
    app = mono.root / "packages/app"
    assert "2 passed" in _pytest(app, "--impacta")
    (app / "tools").mkdir()
    (app / "tools/test_tool.py").write_text("def test_tool():\n    assert True\n")
    (app / "tests/test_more.py").write_text("def test_more():\n    assert True\n")
    found = _select(app)
    assert "tests/test_more.py test file changed" in found
    assert "1 test(s) to run" in found
    assert "tools/test_tool.py::test_tool" not in found
