"""Build the compact context a model needs to judge untraced changes."""

from __future__ import annotations

import ast
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from impacta.config import Config
from impacta.discovery import discover_test_files
from impacta.git import GitError, run_git
from impacta.references import python_files

MAX_DIFF_LINES = 60
MAX_TESTS_PER_FILE = 15
MAX_HINTS = 10


@dataclass
class LLMContext:
    """The prompt body, plus the test ids the model is allowed to answer with."""

    text: str
    test_files: list[str] = field(default_factory=list)
    test_ids: list[str] = field(default_factory=list)


def list_test_functions(root: Path, config: Config) -> dict[str, list[str]]:
    """Test file -> names of the test functions in it (``Class::method`` for classes)."""
    inventory: dict[str, list[str]] = {}
    for test_file in discover_test_files(root, config.test_paths):
        try:
            tree = ast.parse((root / test_file).read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeDecodeError):
            inventory[str(test_file)] = []
            continue
        names = []
        for node in tree.body:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                if node.name.startswith("test"):
                    names.append(node.name)
            elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                names += [
                    f"{node.name}::{item.name}"
                    for item in node.body
                    if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)
                    and item.name.startswith("test")
                ]
        inventory[str(test_file)] = names
    return inventory


def change_excerpt(root: Path, path: str, base: str) -> str:
    """The diff of ``path`` since ``base``, or its beginning if git does not know it."""
    try:
        diff = run_git(root, "diff", "--no-color", "-U2", base, "--", path)
    except GitError:
        diff = ""
    if not diff.strip():
        try:
            lines = (root / path).read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            return "(binary or unreadable file)"
        diff = "\n".join(f"+{line}" for line in lines)
    lines = diff.splitlines()
    if len(lines) > MAX_DIFF_LINES:
        lines = [*lines[:MAX_DIFF_LINES], f"... ({len(lines) - MAX_DIFF_LINES} more lines)"]
    return "\n".join(lines)


def name_hints(root: Path, config: Config, path: str) -> list[str]:
    """Python files mentioning the changed file's stem, e.g. ``currencies`` for currencies.yaml."""
    stem = PurePosixPath(path).stem
    if len(stem) < 4:
        return []
    hits = []
    for file in python_files(root, (*config.source_paths, *config.test_paths)):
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
    base: str = "HEAD",
    *,
    max_chars: int = 12_000,
) -> LLMContext:
    """Describe the untraced changes and the tests available, within ``max_chars``."""
    root = config.root
    inventory = list_test_functions(root, config)
    parts = ["## Changed files that no Python file refers to by name"]
    for path, kind in untraced.items():
        parts.append(f"\n### {path} ({kind})\n```\n{change_excerpt(root, path, base)}\n```")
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
