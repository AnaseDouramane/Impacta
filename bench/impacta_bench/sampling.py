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
    return spread(candidate_commits(root, spec), count)[:count] if count > 0 else []


def spread(items: list[SampledCommit], count: int) -> list[SampledCommit]:
    """All items, the ``count`` evenly spaced ones first.

    The rest follow in order, so a caller that has to skip some of the first
    picks (no usable mutant, say) still gets a deterministic replacement.
    """
    if count <= 0 or count >= len(items):
        return list(items)
    step = len(items) / count
    first = [items[int(index * step)] for index in range(count)]
    chosen = {commit.sha for commit in first}
    return first + [item for item in items if item.sha not in chosen]


def _in_paths(path: str, roots: tuple[str, ...]) -> bool:
    file = PurePosixPath(path)
    return any(root == "." or file.is_relative_to(root) for root in roots)
