"""Load Impacta settings.

They come from ``impacta.toml`` at the project root when it exists, otherwise
from the ``[tool.impacta]`` table of ``pyproject.toml``. A project with a
``go.mod`` and no ``pyproject.toml`` is a Go project unless it says otherwise.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from impacta import languages

PYPROJECT = "pyproject.toml"
IMPACTA_TOML = "impacta.toml"
GO_MOD = "go.mod"
# Files that mark the root of a project, the closest one first.
_ROOT_MARKERS = (IMPACTA_TOML, PYPROJECT, GO_MOD)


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
    # Run the whole suite when the interpreter or an installed package changed.
    check_environment: bool = True
    # Name of a separate map, for suites run in several environments (tox, CI matrix).
    environment: str = ""
    llm: LLMSettings = field(default_factory=LLMSettings)

    @property
    def store_path(self) -> Path:
        """Directory where Impacta keeps its local state."""
        return self.root / self.store_dir

    @property
    def map_path(self) -> Path:
        """The coverage map's file: one per named environment."""
        name = f"map-{self.environment}.sqlite" if self.environment else "map.sqlite"
        return self.store_path / name


_LIST_KEYS = {"source_paths", "test_paths", "ignore", "always_run"}
_STRING_KEYS = {"store_dir", "language", "environment"}
_BOOL_KEYS = {"check_environment"}
_ALLOWED_KEYS = {f.name.replace("_", "-") for f in fields(Config) if f.name != "root"}
_LLM_KEYS = {f.name.replace("_", "-"): f.name for f in fields(LLMSettings)}


def find_project_root(start: Path) -> Path:
    """Return the closest directory at or above ``start`` that holds an impacta.toml,
    a pyproject.toml or a go.mod.

    Falls back to ``start`` itself when there is none.
    """
    start = start.resolve()
    for directory in (start, *start.parents):
        if any((directory / marker).is_file() for marker in _ROOT_MARKERS):
            return directory
    return start


def load_config(start: Path | None = None) -> Config:
    """Load settings for the project containing ``start`` (defaults to the cwd)."""
    root = find_project_root(start or Path.cwd())
    values: dict[str, Any] = {}
    own, pyproject = root / IMPACTA_TOML, root / PYPROJECT
    if own.is_file():
        values = _parse_table(_read_toml(own), own)
    elif pyproject.is_file():
        table = _read_toml(pyproject).get("tool", {}).get("impacta", {})
        if not isinstance(table, dict):
            raise ConfigError(f"{pyproject}: [tool.impacta] must be a table")
        values = _parse_table(table, pyproject)
    if "language" not in values and (root / GO_MOD).is_file() and not pyproject.is_file():
        values["language"] = "go"
    language = languages.get_language(values.get("language", "python"))
    values.setdefault("source_paths", _existing_or_root(root, language.default_source_paths))
    values.setdefault("test_paths", _existing_or_root(root, language.default_test_paths))
    if "environment" not in values and os.environ.get(ENV_ENVIRONMENT):
        values["environment"] = os.environ[ENV_ENVIRONMENT]
    return Config(root=root, **values)


ENV_ENVIRONMENT = "IMPACTA_ENV"


def _existing_or_root(root: Path, defaults: tuple[str, ...]) -> tuple[str, ...]:
    """The default paths that exist; the project root when none does (a flat layout)."""
    existing = tuple(path for path in defaults if (root / path).exists())
    return existing or (".",)


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: invalid TOML ({exc})") from exc


def _parse_table(table: dict[str, Any], source: Path) -> dict[str, Any]:
    unknown = sorted(set(table) - _ALLOWED_KEYS)
    if unknown:
        allowed = ", ".join(sorted(_ALLOWED_KEYS))
        raise ConfigError(
            f"{source}: unknown key(s) in {_where(source)}: {', '.join(unknown)}. "
            f"Allowed: {allowed}"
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
        elif name in _BOOL_KEYS:
            if not isinstance(value, bool):
                raise ConfigError(f"{source}: '{key}' must be true or false")
            values[name] = value
        elif name == "llm":
            values["llm"] = _parse_llm(value, source)
    return values


def _where(source: Path) -> str:
    return "the settings" if source.name == IMPACTA_TOML else "[tool.impacta]"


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
