"""Load Impacta settings from the ``[tool.impacta]`` table in ``pyproject.toml``."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from impacta import languages

PYPROJECT = "pyproject.toml"


class ConfigError(ValueError):
    """Raised when the ``[tool.impacta]`` table is invalid."""


@dataclass(frozen=True)
class LLMSettings:
    """The optional model layer, from ``[tool.impacta.llm]``. Off unless enabled."""

    enabled: bool = False
    provider: str = "openrouter"
    model: str = ""
    base_url: str | None = None
    api_key_env: str | None = None
    timeout: float = 30.0
    input_cost_per_mtok: float | None = None
    output_cost_per_mtok: float | None = None


@dataclass(frozen=True)
class Config:
    """Resolved settings for one project."""

    root: Path
    source_paths: tuple[str, ...] = ("src",)
    test_paths: tuple[str, ...] = ("tests",)
    ignore: tuple[str, ...] = ()
    always_run: tuple[str, ...] = ()
    store_dir: str = ".impacta"
    language: str = "python"  # see impacta.languages
    llm: LLMSettings = field(default_factory=LLMSettings)

    @property
    def store_path(self) -> Path:
        """Directory where Impacta keeps its local state."""
        return self.root / self.store_dir


_LIST_KEYS = {"source_paths", "test_paths", "ignore", "always_run"}
_STRING_KEYS = {"store_dir", "language"}
_ALLOWED_KEYS = {f.name.replace("_", "-") for f in fields(Config) if f.name != "root"}
_LLM_KEYS = {f.name.replace("_", "-"): f.name for f in fields(LLMSettings)}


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
            if name == "language" and value not in languages.names():
                known = ", ".join(languages.names())
                raise ConfigError(f"{source}: unknown language {value!r}. Supported: {known}")
        elif name == "llm":
            values["llm"] = _parse_llm(value, source)
    return values


def _parse_llm(table: object, source: Path) -> LLMSettings:
    if not isinstance(table, dict):
        raise ConfigError(f"{source}: [tool.impacta.llm] must be a table")
    unknown = sorted(set(table) - set(_LLM_KEYS))
    if unknown:
        raise ConfigError(f"{source}: unknown key(s) in [tool.impacta.llm]: {', '.join(unknown)}")
    values: dict[str, Any] = {}
    for key, value in table.items():
        name = _LLM_KEYS[key]
        if name == "enabled":
            if not isinstance(value, bool):
                raise ConfigError(f"{source}: 'llm.enabled' must be true or false")
        elif name in {"timeout", "input_cost_per_mtok", "output_cost_per_mtok"}:
            if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
                raise ConfigError(f"{source}: 'llm.{key}' must be a non-negative number")
            value = float(value)
        elif not isinstance(value, str) or not value:
            raise ConfigError(f"{source}: 'llm.{key}' must be a non-empty string")
        values[name] = value
    settings = LLMSettings(**values)
    if settings.enabled and not settings.model:
        raise ConfigError(f"{source}: [tool.impacta.llm] is enabled but has no 'model'")
    return settings
