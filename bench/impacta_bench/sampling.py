"""Pick the commits to replay."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from impacta_bench.env import git
from impacta_bench.manifest import RepoSpec

HISTORY_DEPTH = 400
MAX_SOURCE_FILES = 6  # very large commits are refactors, not the changes agents make


@dataclass(frozen=True)
class SampledCommit:
    """A commit to replay and the source files it touched."""

    sha: str
    parent: str
    subject: str
    source_files: tuple[str, ...]


def candidate_commits(root: Path, spec: RepoSpec) -> list[SampledCommit]:
    """Non-merge commits behind the pinned ref that modify Python source files."""
    log = git(
        root,
        "log",
        "--no-merges",
        "--first-parent",
        f"--max-count={HISTORY_DEPTH}",
        "--format=%H%x00%P%x00%s",
        spec.ref,
    )
    candidates = []
    for line in log.splitlines():
        sha, parents, subject = line.split("\0", 2)
        parent_list = parents.split()
        if len(parent_list) != 1:
            continue
        changed = git(
            root, "diff", "--name-only", "--diff-filter=M", parent_list[0], sha
        ).splitlines()
        sources = tuple(
            path for path in changed if path.endswith(".py") and _in_paths(path, spec.source_paths)
        )
        if 0 < len(sources) <= MAX_SOURCE_FILES:
            candidates.append(SampledCommit(sha, parent_list[0], subject, sources))
    return candidates


def sample_commits(root: Path, spec: RepoSpec, count: int) -> list[SampledCommit]:
    """``count`` candidates spread evenly over the history, newest first.

    Even spacing is deterministic and avoids clustering on one busy week.
    """
    candidates = candidate_commits(root, spec)
    if count <= 0 or not candidates:
        return []
    if count >= len(candidates):
        return candidates
    step = len(candidates) / count
    return [candidates[int(index * step)] for index in range(count)]


def _in_paths(path: str, roots: tuple[str, ...]) -> bool:
    file = PurePosixPath(path)
    return any(root == "." or file.is_relative_to(root) for root in roots)
