"""Classify changed files that are not Python modules of the project."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import PurePosixPath

DOCS_SUFFIXES = {".md", ".rst", ".adoc"}
DOCS_NAMES = {"LICENSE", "LICENSE.txt", "LICENSE.md", "AUTHORS", "CODEOWNERS"}
DATA_SUFFIXES = {".json", ".yaml", ".yml", ".toml", ".csv", ".tsv", ".ini", ".cfg", ".xml"}
DATA_SUFFIXES |= {".po", ".mo", ".txt", ".env"}
TEMPLATE_SUFFIXES = {".html", ".htm", ".jinja", ".jinja2", ".j2", ".tmpl", ".mako"}

# Kinds that can change what a test sees at runtime.
RUNTIME_KINDS = {"data", "sql", "template", "fixture", "migration", "script", "other"}


def classify(path: str, test_paths: Iterable[str] = ("tests",)) -> str:
    """The kind of a non-module file: docs, ci, data, sql, template, fixture,
    migration, script or other."""
    file = PurePosixPath(path)
    parts = set(file.parts[:-1])
    suffix = file.suffix.lower()
    if file.parts[0] in {".github", ".gitlab", ".circleci"} or file.name.startswith(".pre-commit"):
        return "ci"
    # Under the tests, a document is test data: Sphinx's tests build folders of them.
    in_tests = any(_under(file, test_path) for test_path in test_paths)
    if not in_tests and (
        suffix in DOCS_SUFFIXES or file.name in DOCS_NAMES or file.parts[0] == "docs"
    ):
        return "docs"
    if parts & {"migrations", "alembic"}:
        return "migration"
    if suffix == ".py":
        return "script"
    if in_tests:
        return "fixture"
    if suffix == ".sql":
        return "sql"
    if suffix in TEMPLATE_SUFFIXES or "templates" in parts:
        return "template"
    if suffix in DATA_SUFFIXES:
        return "data"
    return "other"


def runtime_changes(paths: Iterable[str], test_paths: Iterable[str] = ("tests",)) -> dict[str, str]:
    """The changed files, with their kind, that can affect tests at runtime."""
    test_paths = tuple(test_paths)
    kinds = {path: classify(path, test_paths) for path in paths}
    return {path: kind for path, kind in sorted(kinds.items()) if kind in RUNTIME_KINDS}


def _under(file: PurePosixPath, directory: str) -> bool:
    return directory != "." and file.is_relative_to(directory)
