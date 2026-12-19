"""Fetch a repository and give it its own virtual environment."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from impacta_bench.manifest import RepoSpec

IMPACTA_ROOT = Path(__file__).resolve().parents[2]
# Other selection tools, compared on the same mutants (see tools.py). Pinned so
# results can be reproduced; installed in every repository's environment.
TOOL_PACKAGES = (
    "pytest-testmon==2.4.2",
    "pytest-picked==0.5.1",
    "pytest-impacted==0.47.3",
    "pytest-incremental==0.6.0",
)
# Keeps those tools out of every other pytest run, so the ground truth does not change.
DISABLE_TOOLS = (
    "-p",
    "no:testmon",
    "-p",
    "no:picked",
    "-p",
    "no:impacted",
    "-p",
    "no:pytest_incremental",
)


class BenchError(RuntimeError):
    """Raised when a benchmark step fails."""


@dataclass(frozen=True)
class RepoEnv:
    """A checked-out repository and the interpreter that runs its tests."""

    spec: RepoSpec
    root: Path
    python: Path
    store_dir: str  # relative to root, but outside the working tree


def run(
    command: Sequence[str | Path], cwd: Path | None = None, env: Mapping[str, str] | None = None
) -> str:
    """Run a command and return its output, raising ``BenchError`` on failure."""
    result = subprocess.run(
        [str(part) for part in command],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, **env} if env else None,
    )
    if result.returncode != 0:
        raise BenchError(
            f"{' '.join(map(str, command))} failed ({result.returncode}):\n"
            f"{(result.stdout + result.stderr)[-3000:]}"
        )
    return result.stdout


# git commands that may fetch from the network (a partial clone fetches file
# contents on checkout): GitHub sometimes refuses one for a moment.
_FETCHING = {"clone", "checkout", "fetch", "show", "diff", "log", "cat-file"}


def git(root: Path, *args: str) -> str:
    attempts = 4 if args and args[0] in _FETCHING else 1
    for attempt in range(attempts):
        try:
            return run(["git", *args], cwd=root)
        except BenchError:
            if attempt == attempts - 1:
                raise
            time.sleep(5 * 3**attempt)
    raise AssertionError("unreachable")


def venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def prepare(spec: RepoSpec, work_dir: Path) -> RepoEnv:
    """Clone (or reuse) the repository at its pinned ref and install it in a venv."""
    base = work_dir / spec.name
    root = base / "repo"
    if not (root / ".git").is_dir():
        base.mkdir(parents=True, exist_ok=True)
        for attempt in range(4):
            try:
                run(["git", "clone", "--quiet", "--filter=blob:none", spec.url, root])
                break
            except BenchError:
                shutil.rmtree(root, ignore_errors=True)
                if attempt == 3:
                    raise
                time.sleep(5 * 3**attempt)
    try:
        git(root, "cat-file", "-e", f"{spec.ref}^{{commit}}")
    except BenchError:
        git(root, "fetch", "--quiet", "--filter=blob:none", "origin", spec.ref)
    checkout(root, spec.ref)

    venv = base / "venv"
    python = venv_python(venv)
    if not python.exists():
        run(["uv", "venv", "--quiet", "--python", spec.python, venv])
    fingerprint = _install_fingerprint(spec)
    marker = base / "installed.txt"
    if not marker.exists() or marker.read_text() != fingerprint:
        packages: list[str | Path] = []
        for package in spec.install:
            packages.append(package)
        run(
            [
                "uv",
                "pip",
                "install",
                "--quiet",
                "--python",
                python,
                "-e",
                _package(root, spec),
                "-e",
                IMPACTA_ROOT,
                *packages,
                *TOOL_PACKAGES,
            ],
            # A partial clone can leave setuptools-scm without the release tags,
            # and pytest's own repository then installs as version 0.1, which
            # the plugins refuse.
            env={"SETUPTOOLS_SCM_PRETEND_VERSION_FOR_PYTEST": "9.1.0"},
        )
        marker.write_text(fingerprint)
    return RepoEnv(spec=spec, root=root, python=python, store_dir="../impacta-store")


def _package(root: Path, spec: RepoSpec) -> str:
    """The project to install in editable mode, with its extras."""
    path = str((root / spec.package_dir).resolve())
    return f"{path}[{','.join(spec.extras)}]" if spec.extras else path


def checkout(root: Path, commit: str) -> None:
    """Switch the working tree to ``commit``, discarding any local change."""
    git(root, "checkout", "--quiet", "--force", "--detach", commit)
    git(root, "clean", "--quiet", "--force", "-d")
    clear_bytecode(root)


def clear_bytecode(root: Path) -> None:
    """Remove cached bytecode under ``root``.

    Python trusts a ``.pyc`` file when the source's size and modification time,
    in whole seconds, match the ones recorded in it. A checkout or a mutant that
    keeps a file's size (``a + b`` to ``a - b``) within the same second would run
    the old code.
    """
    for cache in root.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)


def _install_fingerprint(spec: RepoSpec) -> str:
    impacta_pyproject = (IMPACTA_ROOT / "pyproject.toml").read_bytes()
    payload = repr(
        (
            spec.ref,
            spec.install,
            spec.python,
            spec.package_dir,
            spec.extras,
            os.fspath(IMPACTA_ROOT),
            TOOL_PACKAGES,
        )
    ).encode()
    return hashlib.sha256(payload + impacta_pyproject).hexdigest()
