"""Report how fresh the coverage map is compared to the working tree."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from impacta.git import GitError, check_ref, run_git
from impacta.store import CoverageMap, file_sha


@dataclass
class MapStatus:
    """How the coverage map relates to the current state of the repository."""

    exists: bool
    commit: str | None = None
    head: str | None = None
    commits_behind: int | None = None
    diverged: bool = False
    built_at: str | None = None
    tests: int = 0
    files: int = 0
    modified_files: list[str] = field(default_factory=list)
    missing_files: list[str] = field(default_factory=list)
    has_baseline: bool = False
    pending: int = 0

    @property
    def usable(self) -> bool:
        """Whether line-level selection can trust this map.

        The map must exist and hold the project's files as it recorded them,
        so that comparing them with the files on disk describes every change
        since. Git history plays no part: the map works on any branch.
        """
        return self.exists and self.tests > 0 and self.has_baseline


def map_status(store: CoverageMap, root: Path) -> MapStatus:
    """Compare the map's commit and file hashes with the repository."""
    stats = store.stats()
    status = MapStatus(
        exists=not store.is_empty(),
        commit=store.commit,
        built_at=store.get_meta("built_at"),
        tests=stats.tests,
        files=stats.files,
        has_baseline=store.has_baseline,
        pending=len(store.pending()),
    )
    for path, sha in store.file_hashes().items():
        current = file_sha(root / path)
        if not current:
            status.missing_files.append(path)
        elif current != sha:
            status.modified_files.append(path)
    try:
        status.head = run_git(root, "rev-parse", "HEAD").strip()
    except GitError:
        return status
    if status.commit:
        try:
            check_ref(status.commit)
            run_git(root, "merge-base", "--is-ancestor", status.commit, status.head)
            count = run_git(root, "rev-list", "--count", f"{status.commit}..{status.head}")
            status.commits_behind = int(count.strip())
        except GitError:
            status.diverged = True
    return status
