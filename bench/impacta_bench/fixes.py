"""Replay real bug fixes, undone.

A mutant is a bug the benchmark invents. A fix commit holds a bug someone
actually wrote: the source before the fix, and a test written to catch it.
Undoing the fix's source while keeping its tests recreates that bug in a
project whose tests know about it, which is what a regression looks like.

The replay starts from the fix commit. The coverage map is recorded there,
and the change to select tests for puts the fixed source files back as they
were before the fix. The tests the fix added or changed stay as they are, so
the full suite shows which of them the old code fails.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from impacta_bench.env import git
from impacta_bench.manifest import RepoSpec
from impacta_bench.mutation import clear_cache
from impacta_bench.sampling import HISTORY_DEPTH, MAX_SOURCE_FILES, SampledCommit

# Words a commit subject uses when it fixes a bug. Only the subject is read: it is
# what the author chose to say first, and bodies mention fixes in passing.
FIX_WORDS = re.compile(
    r"\b(fix(es|ed)?|bug|regression|crash(es)?|broken|incorrect(ly)?|wrong)\b", re.IGNORECASE
)


@dataclass(frozen=True)
class Reversion:
    """A fix commit's source files put back as they were before it."""

    commit: str
    parent: str
    files: tuple[str, ...]
    lines: int  # source lines the fix added or removed
    operator: str = "revert"

    @property
    def id(self) -> str:
        return f"revert:{self.commit[:12]}"

    @property
    def path(self) -> str:
        return self.files[0]

    @property
    def line(self) -> int:
        return 0

    @property
    def paths(self) -> tuple[str, ...]:
        return self.files

    @property
    def size(self) -> int:
        return self.lines

    def apply_to(self, root: Path) -> None:
        """Write the pre-fix version of each source file under ``root``."""
        for path in self.files:
            target = root / path
            target.write_text(git(root, "show", f"{self.parent}:{path}"), encoding="utf-8")
            clear_cache(target)


@dataclass(frozen=True)
class FixCommit:
    """A commit that fixes a bug in the source and changes the tests with it."""

    commit: SampledCommit
    test_files: tuple[str, ...]
    lines: int

    def replay(self) -> SampledCommit:
        """The commit to replay: the fix itself, compared against itself.

        The map is recorded at the fix and the change starts there, so the
        commit is its own base.
        """
        return SampledCommit(
            self.commit.sha, self.commit.sha, self.commit.subject, self.commit.source_files
        )

    def reversion(self) -> Reversion:
        return Reversion(self.commit.sha, self.commit.parent, self.commit.source_files, self.lines)


def fix_commits(root: Path, spec: RepoSpec) -> list[FixCommit]:
    """Commits behind the pinned ref whose subject says they fix something and
    that change both source files and tests.

    Only modified source files count: undoing an added file would leave
    imports of it behind, which is a different kind of change.
    """
    log = git(
        root,
        "log",
        "--no-merges",
        # Not --first-parent: projects that merge pull requests keep their fixes
        # on the merged side.
        f"--max-count={HISTORY_DEPTH}",
        "--format=%H%x00%P%x00%s",
        spec.ref,
    )
    fixes = []
    for line in log.splitlines():
        sha, parents, subject = line.split("\0", 2)
        parent_list = parents.split()
        if len(parent_list) != 1 or not FIX_WORDS.search(subject):
            continue
        status = git(root, "diff", "--name-status", "--no-renames", parent_list[0], sha)
        sources, tests = [], []
        for entry in status.splitlines():
            kind, _, path = entry.partition("\t")
            if not path.endswith(".py"):
                continue
            if _in(path, spec.test_paths) and kind in ("A", "M"):
                tests.append(path)
            elif _in(path, spec.source_paths) and kind == "M":
                sources.append(path)
        if not tests or not 0 < len(sources) <= MAX_SOURCE_FILES:
            continue
        numstat = git(root, "diff", "--numstat", parent_list[0], sha, "--", *sources)
        lines = sum(
            int(added) + int(removed)
            for added, removed, _ in (row.split("\t", 2) for row in numstat.splitlines())
            if added.isdigit() and removed.isdigit()
        )
        commit = SampledCommit(sha, parent_list[0], subject, tuple(sources))
        fixes.append(FixCommit(commit, tuple(tests), lines))
    return fixes


def _in(path: str, roots: tuple[str, ...]) -> bool:
    file = PurePosixPath(path)
    return any(root == "." or file.is_relative_to(root) for root in roots)
