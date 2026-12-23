"""Build the compact context a model needs to judge untraced changes."""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from impacta.baseline import unified_diff
from impacta.config import Config
from impacta.git import GitError, check_ref, ignored, run_git
from impacta.languages import language_for
from impacta.sensitive import is_sensitive, without_secrets

MAX_DIFF_LINES = 60
MAX_LINE_CHARS = 300
MAX_TESTS_PER_FILE = 15
MAX_HINTS = 10


@dataclass
class LLMContext:
    """The prompt body, plus the test ids the model is allowed to answer with."""

    text: str
    test_files: list[str] = field(default_factory=list)
    test_ids: list[str] = field(default_factory=list)


def list_test_functions(root: Path, config: Config) -> dict[str, list[str]]:
    """Test file -> names of the tests in it (``Class::method`` for classes)."""
    language = language_for(config)
    inventory: dict[str, list[str]] = {}
    for test_file in language.test_files(root, config.test_paths):
        try:
            source = (root / test_file).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            inventory[str(test_file)] = []
            continue
        inventory[str(test_file)] = language.tests_in_file(source)
    return inventory


def change_excerpt(root: Path, path: str, base: str | None, before: str | None = None) -> str:
    """The diff of ``path`` since ``base``, or since ``before`` (its earlier text) when
    ``base`` is None; the file's beginning when neither knows it.

    A model provider reads it: nothing of a file that holds secrets by its name or
    that git ignores, and no value that looks like one in any other.
    """
    if is_sensitive(path):
        return "(contents withheld: the file's name says it holds secrets)"
    with contextlib.suppress(GitError):  # no repository: nothing is ignored
        if ignored(root, [path]):
            return "(contents withheld: git ignores the file)"
    if base is None:
        diff = unified_diff(path, before, _read(root / path)) if before is not None else ""
    else:
        try:
            diff = run_git(root, "diff", "--no-color", "-U2", check_ref(base), "--", path)
        except GitError:
            diff = ""
    if not diff.strip():
        try:
            lines = (root / path).read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            return "(binary or unreadable file)"
        diff = "\n".join(f"+{line}" for line in lines)
    lines = diff.splitlines()
    shown = [line[:MAX_LINE_CHARS] for line in lines[:MAX_DIFF_LINES]]
    text = without_secrets("\n".join(shown))
    if len(lines) > MAX_DIFF_LINES:
        text += f"\n... ({len(lines) - MAX_DIFF_LINES} more lines)"
    return text


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def name_hints(root: Path, config: Config, path: str) -> list[str]:
    """Code files mentioning the changed file's stem, e.g. ``currencies`` for currencies.yaml."""
    stem = PurePosixPath(path).stem
    if len(stem) < 4:
        return []
    hits = []
    language = language_for(config)
    for file in language.source_files(root, (*config.source_paths, *config.test_paths)):
        try:
            if stem in (root / file).read_text(encoding="utf-8"):
                hits.append(str(file))
        except (OSError, UnicodeDecodeError):
            continue
    return hits[:MAX_HINTS]


def build_context(
    config: Config,
    untraced: dict[str, str],
    already_selected: Sequence[str],
    base: str | None = "HEAD",
    *,
    max_chars: int = 12_000,
    read_before: Callable[[str], str | None] | None = None,
) -> LLMContext:
    """Describe the untraced changes and the tests available, within ``max_chars``.

    The changes count from ``base``, or, when it is None, from the text
    ``read_before`` gives (the project as the coverage map saw it).
    """
    root = config.root
    inventory = list_test_functions(root, config)
    parts = ["## Changed files that no Python file refers to by name"]
    for path, kind in untraced.items():
        before = read_before(path) if base is None and read_before is not None else None
        excerpt = change_excerpt(root, path, base, before)
        parts.append(f"\n### {path} ({kind})\n```\n{excerpt}\n```")
        hints = name_hints(root, config, path)
        if hints:
            parts.append(
                f"Python files mentioning '{PurePosixPath(path).stem}': {', '.join(hints)}"
            )
    if already_selected:
        shown = list(already_selected)[:30]
        more = len(already_selected) - len(shown)
        parts.append("\n## Already selected (do not repeat)\n" + "\n".join(shown))
        if more > 0:
            parts.append(f"... and {more} more")
    parts.append("\n## Test files and their tests")
    listing = []
    for test_file, names in inventory.items():
        shown_names = names[:MAX_TESTS_PER_FILE]
        extra = (
            f", ... ({len(names) - len(shown_names)} more)" if len(names) > len(shown_names) else ""
        )
        listing.append(f"{test_file}: {', '.join(shown_names)}{extra}")
    head = "\n".join(parts)
    budget = max_chars - len(head) - 1
    kept: list[str] = []
    for line in listing:
        if budget - len(line) - 1 < 0:
            kept.append(f"... ({len(listing) - len(kept)} more test files)")
            break
        kept.append(line)
        budget -= len(line) + 1
    test_ids = [f"{file}::{name}" for file, names in inventory.items() for name in names]
    return LLMContext(
        text=head + "\n" + "\n".join(kept), test_files=list(inventory), test_ids=test_ids
    )
