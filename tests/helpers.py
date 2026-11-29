"""Helpers shared by tests."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

SAMPLE_PROJECT_DIR = Path(__file__).parent / "fixtures" / "sample_project"


def copy_sample_project(destination: Path) -> Path:
    """Copy the sample project to ``destination`` and return it."""
    shutil.copytree(
        SAMPLE_PROJECT_DIR,
        destination,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", ".impacta"),
    )
    return destination


class GitRepo:
    """A throwaway git repository for tests."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.git("init", "--quiet", "--initial-branch=main")
        self.git("config", "user.name", "Test User")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "commit.gpgsign", "false")

    def git(self, *args: str) -> str:
        result = subprocess.run(
            ["git", *args], cwd=self.root, capture_output=True, text=True, check=True
        )
        return result.stdout.strip()

    def write(self, path: str, content: str = "") -> Path:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return target

    def remove(self, path: str) -> None:
        (self.root / path).unlink()

    def rename(self, old: str, new: str) -> None:
        target = self.root / new
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(self.root / old, target)

    def commit(self, message: str = "change") -> str:
        self.git("add", "--all")
        self.git("commit", "--quiet", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")
