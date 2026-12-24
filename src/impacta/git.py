"""Read what changed in a git repository."""

from __future__ import annotations

import hashlib
import posixpath
import re
import subprocess
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from impacta.errors import UserError

ChangeStatus = Literal["added", "modified", "deleted", "renamed"]

_STATUS_CODES: dict[str, ChangeStatus] = {
    "A": "added",
    "C": "added",  # copies are new files
    "M": "modified",
    "T": "modified",  # type change, e.g. file to symlink
    "D": "deleted",
    "R": "renamed",
}


class GitError(UserError, RuntimeError):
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
            # A file in another encoding must not make the whole diff unreadable.
            errors="replace",
            check=False,
        )
    except FileNotFoundError as exc:
        raise GitError("git executable not found") from exc
    if result.returncode != 0:
        message = result.stderr.strip() or f"exit code {result.returncode}"
        raise GitError(f"git {' '.join(args)} failed: {message}")
    return result.stdout


def ignored(root: Path, paths: Iterable[str]) -> set[str]:
    """Those of ``paths``, relative to ``root``, that git ignores; they need not exist."""
    given = "\0".join(sorted(paths))
    if not given:
        return set()
    try:
        result = subprocess.run(
            ["git", "check-ignore", "--stdin", "-z"],
            cwd=root,
            input=given,
            capture_output=True,
            encoding="utf-8",
            errors="surrogateescape",
            check=False,
        )
    except FileNotFoundError as exc:
        raise GitError("git executable not found") from exc
    if result.returncode not in (0, 1):  # 1: none of them is
        raise GitError(f"git check-ignore failed: {result.stderr.strip()}")
    return set(filter(None, result.stdout.split("\0")))


def check_ref(ref: str) -> str:
    """``ref``, unless git would read it as an option.

    Refs come from the command line, CI inputs and agents, and some of git's
    options write files: ``git diff --output=FILE``. No ref starts with a dash.
    """
    if ref.startswith("-"):
        raise GitError(f"not a git ref: {ref!r}")
    return ref


def changed_files(root: Path, base: str, head: str = "HEAD") -> list[ChangedFile]:
    """List the files that differ between two refs, sorted by path."""
    refs = (check_ref(base), check_ref(head))
    # The "--" keeps git from taking a ref it does not know for a path.
    output = run_git(root, "diff", "--name-status", "-z", "--find-renames", *refs, "--")
    return sorted(_in_project(root, parse_name_status(output)), key=lambda change: change.path)


def head_state(root: Path) -> tuple[str, bool]:
    """The commit checked out (empty before the first one), and whether anything differs.

    One ``git status`` instead of a diff and a listing of untracked files: the
    map stamps this after every run.
    """
    output = run_git(
        root,
        "--no-optional-locks",
        "status",
        "--porcelain=v2",
        "-z",
        "--branch",
        "--untracked-files=normal",
    )
    commit, dirty = "", False
    for record in output.split("\0"):
        if record.startswith("# branch.oid "):
            oid = record.split()[2]
            commit = "" if oid == "(initial)" else oid
        elif record and not record.startswith("#"):
            dirty = True
    return commit, dirty


def working_tree_changes(root: Path, base: str = "HEAD") -> list[ChangedFile]:
    """List changes between ``base`` and the working tree, sorted by path.

    Includes staged changes, unstaged changes and untracked files that are not
    ignored by ``.gitignore``.
    """
    tracked = parse_name_status(
        run_git(root, "diff", "--name-status", "-z", "--find-renames", check_ref(base), "--")
    )
    # Untracked files of the whole repository, like the diff: a monorepo's
    # other packages count too.
    untracked = run_git(
        root, "ls-files", "--others", "--exclude-standard", "-z", "--full-name", ":/"
    )
    changes = {change.path: change for change in tracked}
    for path in filter(None, untracked.split("\0")):
        changes.setdefault(path, ChangedFile(path=path, status="added"))
    return sorted(_in_project(root, changes.values()), key=lambda change: change.path)


def _in_project(root: Path, changes: Iterable[ChangedFile]) -> list[ChangedFile]:
    """Re-root paths git gives relative to the repository on the project in ``root``.

    The same when the project is the repository; in a monorepo package,
    ``packages/app/src/x.py`` becomes ``src/x.py`` and a sibling's
    ``packages/core/src/y.py`` becomes ``../core/src/y.py``.
    """
    rebase = _rebaser(root)
    return [
        ChangedFile(
            path=rebase(change.path),
            status=change.status,
            old_path=rebase(change.old_path) if change.old_path else None,
        )
        for change in changes
    ]


def _rebaser(root: Path) -> Callable[[str], str]:
    prefix = run_git(root, "rev-parse", "--show-prefix").strip()
    if not prefix:
        return lambda path: path

    def rebase(path: str) -> str:
        if path.startswith(prefix):
            return path[len(prefix) :]
        return posixpath.relpath(path, prefix.rstrip("/"))

    return rebase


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


_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass
class FileLineChanges:
    """Lines touched in one file.

    ``old_lines`` use the numbering of the file before the change, which is
    what a coverage map recorded at the base commit refers to. A pure
    insertion touches no old line, so the lines around it are used instead:
    code inserted into a function body runs whenever its neighbours run.
    """

    old_path: str | None
    new_path: str | None
    old_lines: set[int] = field(default_factory=set)
    new_lines: set[int] = field(default_factory=set)


def changed_lines(root: Path, base: str, head: str | None = None) -> list[FileLineChanges]:
    """Lines changed between ``base`` and ``head`` (the working tree when ``head`` is None)."""
    args = ["-c", "core.quotePath=false", "diff", "-U0", "--no-color", "--no-ext-diff"]
    args += ["--find-renames", check_ref(base)]
    if head is not None:
        args.append(check_ref(head))
    args.append("--")
    rebase = _rebaser(root)
    changes = parse_unified_diff(run_git(root, *args))
    for change in changes:
        change.old_path = rebase(change.old_path) if change.old_path else None
        change.new_path = rebase(change.new_path) if change.new_path else None
    return changes


def file_at(root: Path, commit: str, path: str) -> str | None:
    """The text of a file at a commit, None when it is not there."""
    try:
        return run_git(root, "show", f"{check_ref(commit)}:./{path}")
    except GitError:
        return None


def parse_unified_diff(diff: str) -> list[FileLineChanges]:
    """Parse ``git diff -U0`` output into per-file line changes."""
    files: list[FileLineChanges] = []
    current: FileLineChanges | None = None
    inside = 0  # lines of the hunk still to come: they are content, whatever they look like
    for line in diff.split("\n"):
        if inside and line[:1] in ("+", "-"):
            inside -= 1
        elif line.startswith("diff --git "):
            current = FileLineChanges(old_path=None, new_path=None)
            files.append(current)
        elif current is None:
            continue
        elif line.startswith("--- "):
            current.old_path = _diff_path(line[4:], "a/")
        elif line.startswith("+++ "):
            current.new_path = _diff_path(line[4:], "b/")
        elif line.startswith("rename from "):
            current.old_path = _diff_path(line[len("rename from ") :], "")
        elif line.startswith("rename to "):
            current.new_path = _diff_path(line[len("rename to ") :], "")
        elif match := _HUNK.match(line):
            old_start, old_count = int(match[1]), int(match[2] or 1)
            new_start, new_count = int(match[3]), int(match[4] or 1)
            inside = old_count + new_count
            if old_count:
                current.old_lines.update(range(old_start, old_start + old_count))
            else:
                current.old_lines.update(n for n in (old_start, old_start + 1) if n > 0)
            current.new_lines.update(range(new_start, new_start + new_count))
    return [change for change in files if change.old_path or change.new_path]


def _diff_path(raw: str, prefix: str) -> str | None:
    raw = raw.rstrip("\t\r")
    if raw == "/dev/null":
        return None
    if raw.startswith('"') and raw.endswith('"') and len(raw) > 1:
        # Git quotes a name with special characters as C does, byte by byte.
        plain = raw[1:-1].encode("latin-1", "backslashreplace").decode("unicode_escape")
        raw = plain.encode("latin-1", "replace").decode("utf-8", "surrogateescape")
    return raw[len(prefix) :] if raw.startswith(prefix) else raw


def code_state(root: Path) -> str:
    """Identify the exact code in the working tree: commit plus local changes.

    Two runs with the same state ran the same code, so a test that passed in
    one and failed in the other is flaky.
    """
    digest = hashlib.sha256()
    try:
        digest.update(run_git(root, "rev-parse", "HEAD").encode())
        digest.update(run_git(root, "diff", "HEAD", "--binary", "--no-ext-diff").encode())
        untracked = run_git(root, "ls-files", "--others", "--exclude-standard", "-z")
    except GitError:
        return ""
    for path in sorted(filter(None, untracked.split("\0"))):
        digest.update(path.encode())
        try:
            digest.update((root / path).read_bytes())
        except OSError:
            continue
    return digest.hexdigest()
