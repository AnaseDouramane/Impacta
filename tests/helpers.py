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


def sample_repo_with_map(repo: GitRepo) -> GitRepo:
    """Put the sample project in ``repo``, commit it and build a coverage map."""
    copy_sample_project(repo.root / "_sample")
    for item in (repo.root / "_sample").iterdir():
        item.rename(repo.root / item.name)
    (repo.root / "_sample").rmdir()
    repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    repo.commit("sample project")
    build_map(repo)
    return repo


def build_map(repo: GitRepo) -> None:
    from impacta.config import load_config
    from impacta.coverage import read_coverage_data, run_with_coverage
    from impacta.store import CoverageMap

    config = load_config(repo.root)
    run = run_with_coverage(config)
    with CoverageMap.open(config) as store:
        store.replace_all(
            read_coverage_data(run.data_file, repo.root, run.results),
            repo.root,
            run.results,
            complete=True,
        )
        store.stamp(repo.root)


def record_map(repo: GitRepo) -> None:
    """Build the map as ``impacta map build`` does, with the packages and files it follows."""
    from impacta.config import load_config
    from impacta.languages import language_for
    from impacta.recording import finish_run, start_build

    config = load_config(repo.root)
    language = language_for(config)
    start = start_build(config)
    run = language.run_with_coverage(config)
    recorded = finish_run(
        config,
        start,
        run.results,
        language.read_coverage(run, config),
        collection=run.collection,
        whole_suite=True,
    )
    assert recorded.action == "built", recorded


def edit_line(path: Path, number: int, text: str) -> None:
    lines = path.read_text(encoding="utf-8").splitlines()
    lines[number - 1] = text
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
