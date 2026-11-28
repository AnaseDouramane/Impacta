"""Cache parsed imports on disk, keyed by the hash of each file's content."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any

from impacta import imports
from impacta.imports import ImportStatement
from impacta.log import event, get_logger

logger = get_logger("cache")

CACHE_VERSION = 1


class ImportCache:
    """Remember the imports of each file content so unchanged files are not re-parsed.

    Keys are SHA-256 hashes of file contents, so a file that moves keeps its
    entry and a file that changes gets a new one. Entries not used during a
    session are dropped on save, which keeps the cache from growing forever.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self.hits = 0
        self.misses = 0
        self._entries: dict[str, list[ImportStatement]] = self._load()
        self._used: set[str] = set()
        self._dirty = False

    def parse(self, file: Path) -> list[ImportStatement]:
        """Return the imports of ``file``, parsing it only if its content is new."""
        try:
            data = file.read_bytes()
        except OSError as exc:
            logger.warning(event("cannot read file", path=file, error=type(exc).__name__))
            return []
        key = hashlib.sha256(data).hexdigest()
        self._used.add(key)
        cached = self._entries.get(key)
        if cached is not None:
            self.hits += 1
            return cached
        self.misses += 1
        try:
            statements = imports.extract_imports(data.decode("utf-8"), filename=str(file))
        except (UnicodeDecodeError, SyntaxError, ValueError) as exc:
            logger.warning(event("cannot parse file", path=file, error=type(exc).__name__))
            statements = []
        self._entries[key] = statements
        self._dirty = True
        return statements

    def save(self) -> None:
        """Write used entries to disk, atomically."""
        if not self._dirty and self._used == set(self._entries):
            return
        entries = {key: self._entries[key] for key in sorted(self._used) if key in self._entries}
        payload = {
            "version": CACHE_VERSION,
            "entries": {key: [asdict(s) for s in value] for key, value in entries.items()},
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(dir=self.path.parent, prefix=".imports-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, separators=(",", ":"))
        Path(temp_name).replace(self.path)
        self._entries = entries
        self._dirty = False

    def _load(self) -> dict[str, list[ImportStatement]]:
        try:
            payload: dict[str, Any] = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if payload.get("version") != CACHE_VERSION:
            return {}
        try:
            return {
                key: [_statement(item) for item in items]
                for key, items in payload["entries"].items()
            }
        except (KeyError, TypeError, AttributeError):
            return {}


def _statement(item: dict[str, Any]) -> ImportStatement:
    return ImportStatement(
        module=item["module"],
        names=tuple(item["names"]),
        level=item["level"],
        lineno=item["lineno"],
        type_checking=item["type_checking"],
    )
