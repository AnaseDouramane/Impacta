"""The project as the coverage map last saw it, and what changed since.

The map keeps a manifest of the project's files (path, content hash, size and
modification time) and the text of each file, as they were when its coverage
was recorded. Comparing that manifest with the files on disk tells what
changed, and diffing the stored text with the current one tells which lines
changed, in the map's own numbering. None of it needs git: a project that is
not a repository, or changes that were never committed, work the same way.
"""

from __future__ import annotations

import difflib
import hashlib
import os
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from impacta.git import ChangedFile, FileLineChanges, GitError, run_git

# Directories that never hold project files worth tracking.
SKIPPED_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".tox",
        ".nox",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        "site-packages",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".hypothesis",
        ".eggs",
        "build",
        "dist",
        "htmlcov",
    }
)
# Text kept for diffing; bigger files count as changed everywhere when they change.
MAX_TEXT_BYTES = 1024 * 1024


@dataclass(frozen=True)
class FileState:
    """One project file, as seen at some point."""

    sha: str
    size: int
    mtime_ns: int


Manifest = dict[str, FileState]


def content_sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def scan(
    root: Path,
    previous: Mapping[str, FileState] | None = None,
    *,
    skip: Iterable[str] = (),
) -> Manifest:
    """Hash every project file under ``root``.

    A file whose size and modification time match ``previous`` keeps its old
    hash without being read again, the way git's index does. Files git
    ignores are left out when ``root`` is a repository; otherwise the usual
    tool and environment directories are. ``skip`` names more directories
    (relative to ``root``) to leave out, such as Impacta's own store.
    """
    previous = previous or {}
    skipped = {s.strip("/") for s in skip}
    manifest: Manifest = {}
    for relative in _project_files(root, skipped):
        path = root / relative
        try:
            stat = path.stat()
        except OSError:
            continue
        old = previous.get(relative)
        if old is not None and old.size == stat.st_size and old.mtime_ns == stat.st_mtime_ns:
            manifest[relative] = old
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        manifest[relative] = FileState(content_sha(data), stat.st_size, stat.st_mtime_ns)
    return manifest


def _project_files(root: Path, skipped: set[str]) -> Iterator[str]:
    try:
        # Run in root, ls-files lists paths relative to it, even in a subdirectory of the repo.
        output = run_git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
    except GitError:
        yield from _walk(root, root, skipped)
        return
    for name in sorted(set(filter(None, output.split("\0")))):
        parts = name.split("/")
        if any(part in SKIPPED_DIRS for part in parts[:-1]):
            continue
        if any(name == s or name.startswith(f"{s}/") for s in skipped):
            continue
        if (root / name).is_file():
            yield name


def _walk(root: Path, directory: Path, skipped: set[str]) -> Iterator[str]:
    try:
        entries = sorted(os.scandir(directory), key=lambda e: e.name)
    except OSError:
        return
    for entry in entries:
        relative = Path(entry.path).relative_to(root).as_posix()
        if entry.is_dir(follow_symlinks=False):
            if entry.name in SKIPPED_DIRS or entry.name.endswith(".egg-info"):
                continue
            if relative in skipped or (Path(entry.path) / "pyvenv.cfg").is_file():
                continue
            yield from _walk(root, Path(entry.path), skipped)
        elif entry.is_file(follow_symlinks=False):
            yield relative


def stat_all(root: Path, *, skip: Iterable[str] = ()) -> dict[str, tuple[int, int]]:
    """Size and modification time of every project file: a cheap way to notice edits."""
    skipped = {s.strip("/") for s in skip}
    stats: dict[str, tuple[int, int]] = {}
    for relative in _project_files(root, skipped):
        try:
            stat = (root / relative).stat()
        except OSError:
            continue
        stats[relative] = (stat.st_size, stat.st_mtime_ns)
    return stats


def changed_files(old: Mapping[str, FileState], new: Mapping[str, FileState]) -> list[ChangedFile]:
    """Files added, modified or deleted between two manifests, sorted by path.

    A rename shows as a deletion and an addition, which selects at least as
    much as following it would.
    """
    changes = [
        ChangedFile(path, "modified")
        for path in old.keys() & new.keys()
        if old[path].sha != new[path].sha
    ]
    changes += [ChangedFile(path, "added") for path in new.keys() - old.keys()]
    changes += [ChangedFile(path, "deleted") for path in old.keys() - new.keys()]
    return sorted(changes, key=lambda change: change.path)


def decode(data: bytes | None) -> str | None:
    if data is None or len(data) > MAX_TEXT_BYTES:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _lines(text: str) -> list[str]:
    return text.splitlines()


def line_changes(
    path: str,
    old_text: str | None,
    new_text: str | None,
    *,
    old_size: int | None,
    new_size: int | None,
) -> FileLineChanges:
    """The lines that changed in one file, encoded as ``git diff -U0`` would give them.

    ``old_size`` and ``new_size`` are the file's size before and after, None
    when it did not exist. ``old_lines`` count in the old file and
    ``new_lines`` in the new one. A pure insertion touches no old line, so
    the old lines around it stand in for it. A side whose text cannot be
    read (binary, or too big to keep) counts as changed on every line.
    """
    change = FileLineChanges(
        old_path=path if old_size is not None else None,
        new_path=path if new_size is not None else None,
    )
    unreadable = old_text is None or new_text is None
    if old_size is not None and unreadable:
        change.old_lines = _every_line(old_text, old_size)
    if new_size is not None and (unreadable or old_size is None):
        change.new_lines = _every_line(new_text, new_size)
    if old_size is None or new_size is None or old_text is None or new_text is None:
        return change
    for tag, i1, i2, j1, j2 in _opcodes(_lines(old_text), _lines(new_text)):
        if tag == "equal":
            continue
        if i2 > i1:
            change.old_lines.update(range(i1 + 1, i2 + 1))
        else:  # pure insertion after old line i1
            change.old_lines.update(n for n in (i1, i1 + 1) if n > 0)
        change.new_lines.update(range(j1 + 1, j2 + 1))
    return change


def _every_line(text: str | None, size: int) -> set[int]:
    count = max(len(text.splitlines()), 1) if text is not None else min(size, 200_000) + 1
    return set(range(1, count + 1))


def _opcodes(old: list[str], new: list[str]) -> list[tuple[str, int, int, int, int]]:
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    return [(str(tag), i1, i2, j1, j2) for tag, i1, i2, j1, j2 in matcher.get_opcodes()]


def line_map(old_text: str, new_text: str) -> dict[int, int]:
    """Where each unchanged line of the old text is in the new one (1-based)."""
    mapping: dict[int, int] = {}
    for tag, i1, i2, j1, _ in _opcodes(_lines(old_text), _lines(new_text)):
        if tag == "equal":
            for offset in range(i2 - i1):
                mapping[i1 + offset + 1] = j1 + offset + 1
    return mapping


def unified_diff(path: str, old_text: str | None, new_text: str | None, context: int = 2) -> str:
    """A readable diff of one file, like ``git diff`` prints it."""
    old = (old_text or "").splitlines(keepends=True)
    new = (new_text or "").splitlines(keepends=True)
    return "".join(difflib.unified_diff(old, new, f"a/{path}", f"b/{path}", n=context))
