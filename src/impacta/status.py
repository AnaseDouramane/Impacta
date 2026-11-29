"""Report how fresh the coverage map is compared to the working tree."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from impacta.git import GitError, run_git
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
    stale_files: list[str] = field(default_factory=list)

    @property
    def usable(self) -> bool:
        """Whether line-level selection can trust this map.

        The map must exist and its commit must be an ancestor of HEAD, so a
        diff from that commit describes the changes since it was built.
        """
        return self.exists and self.tests > 0 and self.commit is not None and not self.diverged


def map_status(store: CoverageMap, root: Path) -> MapStatus:
    """Compare the map's commit and file hashes with the repository."""
    stats = store.stats()
    status = MapStatus(
        exists=not store.is_empty(),
        commit=store.commit,
        built_at=store.get_meta("built_at"),
        tests=stats.tests,
        files=stats.files,
        stale_files=sorted(store.stale_files()),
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
            run_git(root, "merge-base", "--is-ancestor", status.commit, status.head)
            count = run_git(root, "rev-list", "--count", f"{status.commit}..{status.head}")
            status.commits_behind = int(count.strip())
        except GitError:
            status.diverged = True
    return status
