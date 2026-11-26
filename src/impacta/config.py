"""Load Impacta settings from the ``[tool.impacta]`` table in ``pyproject.toml``."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

PYPROJECT = "pyproject.toml"


class ConfigError(ValueError):
    """Raised when the ``[tool.impacta]`` table is invalid."""


@dataclass(frozen=True)
class Config:
    """Resolved settings for one project."""

    root: Path
    source_paths: tuple[str, ...] = ("src",)
    test_paths: tuple[str, ...] = ("tests",)
    ignore: tuple[str, ...] = ()
    always_run: tuple[str, ...] = ()
    store_dir: str = ".impacta"

    @property
    def store_path(self) -> Path:
        """Directory where Impacta keeps its local state."""
        return self.root / self.store_dir


_LIST_KEYS = {"source_paths", "test_paths", "ignore", "always_run"}
_STRING_KEYS = {"store_dir"}
_ALLOWED_KEYS = {f.name.replace("_", "-") for f in fields(Config) if f.name != "root"}


def find_project_root(start: Path) -> Path:
    """Return the closest directory at or above ``start`` that holds a pyproject.toml.

    Falls back to ``start`` itself when no pyproject.toml is found.
    """
    start = start.resolve()
    for directory in (start, *start.parents):
        if (directory / PYPROJECT).is_file():
            return directory
    return start


def load_config(start: Path | None = None) -> Config:
    """Load settings for the project containing ``start`` (defaults to the cwd)."""
    root = find_project_root(start or Path.cwd())
    pyproject = root / PYPROJECT
    if not pyproject.is_file():
        return Config(root=root)

    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{pyproject}: invalid TOML ({exc})") from exc

    table = data.get("tool", {}).get("impacta", {})
    if not isinstance(table, dict):
        raise ConfigError(f"{pyproject}: [tool.impacta] must be a table")
    return Config(root=root, **_parse_table(table, pyproject))


def _parse_table(table: dict[str, Any], source: Path) -> dict[str, Any]:
    unknown = sorted(set(table) - _ALLOWED_KEYS)
    if unknown:
        allowed = ", ".join(sorted(_ALLOWED_KEYS))
        raise ConfigError(
            f"{source}: unknown key(s) in [tool.impacta]: {', '.join(unknown)}. Allowed: {allowed}"
        )

    values: dict[str, Any] = {}
    for key, value in table.items():
        name = key.replace("-", "_")
        if name in _LIST_KEYS:
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise ConfigError(f"{source}: '{key}' must be a list of strings")
            values[name] = tuple(value)
        elif name in _STRING_KEYS:
            if not isinstance(value, str) or not value:
                raise ConfigError(f"{source}: '{key}' must be a non-empty string")
            values[name] = value
    return values
