"""Read what changed in a git repository."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

ChangeStatus = Literal["added", "modified", "deleted", "renamed"]

_STATUS_CODES: dict[str, ChangeStatus] = {
    "A": "added",
    "C": "added",  # copies are new files
    "M": "modified",
    "T": "modified",  # type change, e.g. file to symlink
    "D": "deleted",
    "R": "renamed",
}


class GitError(RuntimeError):
    """Raised when a git command fails."""


@dataclass(frozen=True)
class ChangedFile:
    """A file touched by a change, with paths relative to the repository root."""

    path: str
    status: ChangeStatus
    old_path: str | None = None


def run_git(root: Path, *args: str) -> str:
    """Run a git command in ``root`` and return its standard output."""
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
    except FileNotFoundError as exc:
        raise GitError("git executable not found") from exc
    if result.returncode != 0:
        message = result.stderr.strip() or f"exit code {result.returncode}"
        raise GitError(f"git {' '.join(args)} failed: {message}")
    return result.stdout


def changed_files(root: Path, base: str, head: str = "HEAD") -> list[ChangedFile]:
    """List the files that differ between two refs, sorted by path."""
    output = run_git(root, "diff", "--name-status", "-z", "--find-renames", base, head)
    return sorted(parse_name_status(output), key=lambda change: change.path)


def working_tree_changes(root: Path, base: str = "HEAD") -> list[ChangedFile]:
    """List changes between ``base`` and the working tree, sorted by path.

    Includes staged changes, unstaged changes and untracked files that are not
    ignored by ``.gitignore``.
    """
    tracked = parse_name_status(
        run_git(root, "diff", "--name-status", "-z", "--find-renames", base)
    )
    untracked = run_git(root, "ls-files", "--others", "--exclude-standard", "-z")
    changes = {change.path: change for change in tracked}
    for path in filter(None, untracked.split("\0")):
        changes.setdefault(path, ChangedFile(path=path, status="added"))
    return sorted(changes.values(), key=lambda change: change.path)


def parse_name_status(output: str) -> list[ChangedFile]:
    """Parse the output of ``git diff --name-status -z``."""
    fields = output.split("\0")
    changes: list[ChangedFile] = []
    index = 0
    while index < len(fields) and fields[index]:
        code = fields[index][0]
        status = _STATUS_CODES.get(code)
        if status is None:
            raise GitError(f"unexpected git status code: {fields[index]!r}")
        if code in ("R", "C"):
            old_path, new_path = fields[index + 1], fields[index + 2]
            old = old_path if code == "R" else None
            changes.append(ChangedFile(path=new_path, status=status, old_path=old))
            index += 3
        else:
            changes.append(ChangedFile(path=fields[index + 1], status=status))
            index += 2
    return changes
