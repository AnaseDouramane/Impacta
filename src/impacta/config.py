"""Load Impacta settings.

They come from ``impacta.toml`` at the project root when it exists, otherwise
from the ``[tool.impacta]`` table of ``pyproject.toml``.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

from impacta import languages
from impacta.errors import UserError

PYPROJECT = "pyproject.toml"
IMPACTA_TOML = "impacta.toml"
# Files that mark the root of a project, the closest one first.
_ROOT_MARKERS = (IMPACTA_TOML, PYPROJECT)


class ConfigError(UserError, ValueError):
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


# What pytest skips when looking for tests in a folder, unless configured.
PYTEST_NORECURSEDIRS = (
    "*.egg",
    ".*",
    "_darcs",
    "build",
    "CVS",
    "dist",
    "node_modules",
    "venv",
    "{arch}",
)


# The files pytest collects tests from, unless configured (``python_files``).
PYTEST_PYTHON_FILES = ("test_*.py", "*_test.py")


@dataclass(frozen=True)
class Config:
    """Resolved settings for one project."""

    root: Path
    source_paths: tuple[str, ...] = ("src",)
    test_paths: tuple[str, ...] = ("tests",)
    ignore: tuple[str, ...] = ()
    always_run: tuple[str, ...] = ()
    # Folder patterns the test runner never collects from (pytest's norecursedirs).
    skip_dirs: tuple[str, ...] = PYTEST_NORECURSEDIRS
    # File patterns the test runner collects tests from (pytest's python_files).
    test_files: tuple[str, ...] = PYTEST_PYTHON_FILES
    store_dir: str = ".impacta"
    language: str = "python"  # see impacta.languages
    # Run the whole suite when the interpreter or an installed package changed.
    check_environment: bool = True
    # Measure the Python child processes tests start (subprocess, multiprocessing):
    # slower first runs on suites that start many, but changes reached only
    # through a child select the test that started it.
    measure_children: bool = True
    # Name of a separate map, for suites run in several environments (tox, CI matrix).
    environment: str = ""
    llm: LLMSettings = field(default_factory=LLMSettings)

    @property
    def store_path(self) -> Path:
        """Directory where Impacta keeps its local state."""
        return self.root / self.store_dir

    @property
    def outside_paths(self) -> tuple[str, ...]:
        """Folders beyond the project root it tracks: other packages of a monorepo."""
        return tuple(
            path for path in (*self.source_paths, *self.test_paths) if path.startswith("../")
        )

    @property
    def map_path(self) -> Path:
        """The coverage map's file: one per named environment."""
        name = f"map-{self.environment}.sqlite" if self.environment else "map.sqlite"
        return self.store_path / name


_LIST_KEYS = {"source_paths", "test_paths", "ignore", "always_run", "skip_dirs", "test_files"}
_STRING_KEYS = {"store_dir", "language", "environment"}
_BOOL_KEYS = {"check_environment", "measure_children"}
_ALLOWED_KEYS = {f.name.replace("_", "-") for f in fields(Config) if f.name != "root"}
_LLM_KEYS = {f.name.replace("_", "-"): f.name for f in fields(LLMSettings)}


def find_project_root(start: Path) -> Path:
    """Return the closest directory at or above ``start`` that holds an impacta.toml,
    or a pyproject.toml.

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
    language = languages.get_language(values.get("language", "python"))
    detected = {"source_paths"} - values.keys()
    if detected:
        defaults = _existing_or_root(root, language.default_source_paths)
        if values.get("language", "python") == "python":
            # Packages of the same monorepo (a uv workspace, a sibling installed
            # with pip install -e): a change there reaches this project's tests.
            defaults += tuple(p for p in local_packages(root) if p not in defaults)
        values["source_paths"] = defaults
    if "test_paths" not in values and values.get("language", "python") == "python":
        testpaths = pytest_testpaths(root)
        if testpaths:
            values["test_paths"] = testpaths
    values.setdefault("test_paths", _existing_or_root(root, language.default_test_paths))
    if (
        "source_paths" in detected
        and values.get("language", "python") == "python"
        and "." not in values["source_paths"]
        and _has_code_elsewhere(root, (*values["source_paths"], *values["test_paths"]))
    ):
        # src/ holds the package, and tools/ or scripts/ code the tests may use too.
        # Last: names inside src/ are counted from there.
        values["source_paths"] = (*values["source_paths"], ".")
    if values.get("language", "python") == "python":
        values.setdefault("skip_dirs", pytest_norecursedirs(root))
        values.setdefault("test_files", pytest_python_files(root))
    if "environment" not in values and os.environ.get(ENV_ENVIRONMENT):
        values["environment"] = os.environ[ENV_ENVIRONMENT]
    config = Config(root=root, **values)
    if config.store_path.exists() and not config.store_path.is_dir():
        raise ConfigError(
            f"{config.store_path} is a file, and Impacta keeps its map in a folder of that name: "
            "move it, or choose another folder with store-dir"
        )
    return config


ENV_ENVIRONMENT = "IMPACTA_ENV"


def local_packages(root: Path) -> list[str]:
    """Code of other projects installed in editable mode in this interpreter.

    Relative to ``root`` (``../core/src``): their changes reach this
    project's tests as surely as its own. The project itself, and anything
    inside it, is left out.
    """
    import importlib.metadata
    import json
    from urllib.parse import unquote, urlparse
    from urllib.request import url2pathname

    found: list[str] = []
    resolved_root = root.resolve()
    for dist in importlib.metadata.distributions():
        try:
            text = dist.read_text("direct_url.json")
        except (OSError, ValueError):
            continue
        if not text:
            continue
        try:
            info = json.loads(text)
        except ValueError:
            continue
        if not info.get("dir_info", {}).get("editable"):
            continue
        if dist.metadata["Name"] == "impacta":
            continue  # the tool, not the project (when Impacta itself is developed)
        url = urlparse(str(info.get("url", "")))
        if url.scheme != "file":
            continue
        path = Path(url2pathname(unquote(url.path))).resolve()  # C:\\... on Windows
        if path == resolved_root or path.is_relative_to(resolved_root):
            continue
        if resolved_root.is_relative_to(path):
            continue  # a project containing this one: its code is not a package of it
        if (path / "src").is_dir():
            path = path / "src"
        if not path.is_dir():
            continue
        try:
            relative = Path(os.path.relpath(path, resolved_root)).as_posix()
        except ValueError:  # another drive on Windows
            continue
        if relative not in found:
            found.append(relative)
    return sorted(found)


def _existing_or_root(root: Path, defaults: tuple[str, ...]) -> tuple[str, ...]:
    """The default paths that exist; the project root when none does (a flat layout)."""
    existing = tuple(path for path in defaults if (root / path).exists())
    return existing or (".",)


# Python files at the top of a project that its tests do not import.
_PROJECT_SCRIPTS = {"setup.py", "conftest.py", "noxfile.py", "fabfile.py", "dodo.py"}
_MAX_LOOKED_AT = 5000


def _has_code_elsewhere(root: Path, known: tuple[str, ...]) -> bool:
    """Whether the project keeps Python code outside the folders in ``known``."""
    from impacta.discovery import SKIPPED_DIRS

    apart = {(root / path).resolve() for path in known}
    pending = [root]
    looked_at = 0
    while pending:
        folder = pending.pop(0)
        try:
            entries = sorted(os.scandir(folder), key=lambda entry: entry.name)
        except OSError:
            continue
        looked_at += len(entries)
        for entry in entries:
            if entry.name.startswith(".") or entry.name in SKIPPED_DIRS:
                continue
            if entry.is_dir(follow_symlinks=False):
                path = Path(entry.path)
                if path.resolve() not in apart and not (path / "pyvenv.cfg").is_file():
                    pending.append(path)
            elif entry.name.endswith(".py") and not (
                (folder == root and entry.name in _PROJECT_SCRIPTS)
                or any(fnmatch(entry.name, pattern) for pattern in PYTEST_PYTHON_FILES)
            ):
                return True
        if looked_at > _MAX_LOOKED_AT:
            return True  # too much to look at: measure it all
    return False


def pytest_testpaths(root: Path) -> tuple[str, ...]:
    """The ``testpaths`` pytest is configured with, when they exist.

    A glob pattern in ``testpaths`` is expanded.
    """
    return _existing_testpaths(root, pytest_setting(root, "testpaths"))


def pytest_norecursedirs(root: Path) -> tuple[str, ...]:
    """The folder patterns pytest does not look into for tests (``norecursedirs``)."""
    raw = pytest_setting(root, "norecursedirs")
    if isinstance(raw, str):
        return tuple(raw.split())
    if isinstance(raw, list):
        return tuple(str(entry) for entry in raw)
    return PYTEST_NORECURSEDIRS


def pytest_python_files(root: Path) -> tuple[str, ...]:
    """The file patterns pytest collects tests from (``python_files``)."""
    raw = pytest_setting(root, "python_files")
    if isinstance(raw, str):
        return tuple(raw.split())
    if isinstance(raw, list):
        return tuple(str(entry) for entry in raw)
    return PYTEST_PYTHON_FILES


def pytest_setting(root: Path, key: str) -> object:
    """A setting from the file pytest takes its configuration from, if set.

    pytest reads the first of these files that configures it: ``pytest.toml``,
    ``.pytest.toml``, ``pytest.ini``, ``.pytest.ini``, ``pyproject.toml``,
    ``tox.ini``, ``setup.cfg``.
    """
    for name in ("pytest.toml", ".pytest.toml"):
        if (root / name).is_file():
            table = _read_toml(root / name).get("pytest", {})
            return table.get(key) if isinstance(table, dict) else None
    for name in ("pytest.ini", ".pytest.ini"):
        if (root / name).is_file():
            return _ini_value(root / name, "pytest", key)
    pyproject = root / PYPROJECT
    if pyproject.is_file():
        tool = _read_toml(pyproject).get("tool", {})
        table = tool.get("pytest", {}) if isinstance(tool, dict) else {}
        if isinstance(table, dict) and table:
            options = table.get("ini_options", table)
            return options.get(key) if isinstance(options, dict) else None
    for name, section in (("tox.ini", "pytest"), ("setup.cfg", "tool:pytest")):
        if (root / name).is_file() and _has_section(root / name, section):
            return _ini_value(root / name, section, key)
    return None


def _has_section(path: Path, section: str) -> bool:
    import configparser

    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(path, encoding="utf-8")
    except (configparser.Error, UnicodeDecodeError):
        return False
    return parser.has_section(section)


def _ini_value(path: Path, section: str, key: str) -> str | None:
    import configparser

    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(path, encoding="utf-8")
    except (configparser.Error, UnicodeDecodeError):
        return None
    if not parser.has_section(section):
        return None
    return parser.get(section, key, fallback=None)


def _existing_testpaths(root: Path, raw: object) -> tuple[str, ...]:
    if isinstance(raw, str):
        entries = raw.split()
    elif isinstance(raw, list):
        entries = [str(entry) for entry in raw]
    else:
        return ()
    found: list[str] = []
    for entry in entries:
        if any(char in entry for char in "*?["):
            found += sorted(p.relative_to(root).as_posix() for p in root.glob(entry) if p.is_dir())
        elif (root / entry).exists():
            found.append(entry.rstrip("/"))
    return tuple(dict.fromkeys(found))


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
