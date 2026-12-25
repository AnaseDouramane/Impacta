"""Changes whose effect cannot be traced, so they widen the selection."""

from __future__ import annotations

import tomllib
from collections.abc import Callable, Iterable
from fnmatch import fnmatch
from pathlib import PurePosixPath
from typing import Any

from impacta.git import ChangedFile
from impacta.parsing import parse

# Files that can change how every test behaves: packaging, dependencies,
# interpreter version and pytest configuration.
FULL_SUITE_PATTERNS = (
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "tox.ini",
    "pytest.ini",
    ".python-version",
    "uv.lock",
    "poetry.lock",
    "pdm.lock",
    "Pipfile",
    "Pipfile.lock",
    "requirements*.txt",
    "constraints*.txt",
)


def is_rule_file(path: str) -> bool:
    """Whether a rule already decides what this file's change means for tests."""
    name = PurePosixPath(path).name
    return name == "conftest.py" or any(fnmatch(name, p) for p in FULL_SUITE_PATTERNS)


# Parts of pyproject.toml that tests cannot see: metadata shown on package indexes,
# and the settings of tools other than the test runner and the build.
_PROJECT_METADATA = {
    "version",
    "description",
    "readme",
    "authors",
    "maintainers",
    "keywords",
    "classifiers",
    "urls",
    "license",
    "license-files",
}
_OTHER_TOOLS = {
    "ruff",
    "mypy",
    "pyright",
    "black",
    "isort",
    "pylint",
    "flake8",
    "codespell",
    "towncrier",
    "bumpversion",
    "commitizen",
    "coverage",
    "docformatter",
    "pydocstyle",
    "interrogate",
    "pyupgrade",
    "repo-review",
    "impacta",
    "tox",
    "ty",
    "basedpyright",
    "pyrefly",
    "typos",
    "vulture",
    "bandit",
    "deptry",
    "cibuildwheel",
    "check-manifest",
    "pyproject-fmt",
    "semantic_release",
    "autopep8",
    "yapf",
    "mdformat",
}

# What only says which packages to install: with the installed packages
# compared on every run, these change nothing until installed.
DEPENDENCY_PATTERNS = (
    ".python-version",
    "uv.lock",
    "poetry.lock",
    "pdm.lock",
    "Pipfile",
    "Pipfile.lock",
    "requirements*.txt",
    "constraints*.txt",
)
_PROJECT_DEPENDENCIES = {"dependencies", "optional-dependencies", "requires-python"}
_DEPENDENCY_TOOLS = {"uv", "pdm"}
# Poetry keeps the package's metadata and dependencies in its own table (rich).
_POETRY_METADATA = _PROJECT_METADATA | {"homepage", "repository", "documentation"}
_POETRY_DEPENDENCIES = {"dependencies", "dev-dependencies", "group", "extras"}

ContentPair = Callable[[str], tuple[str | None, str | None]]


def full_suite_reasons(
    changes: Iterable[ChangedFile],
    contents: ContentPair | None = None,
    *,
    installs_checked: bool = False,
) -> list[str]:
    """Reasons to run every test, one per triggering file.

    With ``contents``, which returns a file before and after the change, a
    ``pyproject.toml`` whose changes are all in metadata or in other tools'
    settings (a version bump, a new linter rule) does not count.

    With ``installs_checked`` (each run compares the installed packages with
    the map's), declared dependencies do not count either: lock and
    requirements files, ``.python-version``, and the dependency parts of
    ``pyproject.toml``. Until installed they change nothing a test sees, and
    once installed the comparison runs every test.
    """
    reasons = []
    for change in changes:
        for path in filter(None, (change.path, change.old_path)):
            name = PurePosixPath(path).name
            if not any(fnmatch(name, pattern) for pattern in FULL_SUITE_PATTERNS):
                continue
            if installs_checked and any(fnmatch(name, p) for p in DEPENDENCY_PATTERNS):
                break
            if (
                name == "pyproject.toml"
                and contents is not None
                and not pyproject_affects_tests(*contents(path), installs_checked=installs_checked)
            ):
                break
            if (
                name in _INI_FILES
                and contents is not None
                and not ini_affects_tests(name, *contents(path), installs_checked=installs_checked)
            ):
                break
            if (
                name == "setup.py"
                and contents is not None
                and not setup_py_affects_tests(*contents(path), installs_checked=installs_checked)
            ):
                break
            reasons.append(f"{path} changed and can affect every test")
            break
    return reasons


# Sections of setup.cfg and tox.ini that tests can see: pytest's own, and the
# package's options (what it is made of, its entry points). tox.ini's tox sections
# say how tox runs pytest, not what a run of pytest does.
_INI_FILES = {"setup.cfg", "tox.ini"}
_SETUP_CFG_UNSEEN = {
    "metadata",
    "flake8",
    "pycodestyle",
    "pep8",
    "pydocstyle",
    "isort",
    "mypy",
    "bdist_wheel",
    "sdist",
    "egg_info",
    "aliases",
    "codespell",
    "check-manifest",
    "darglint",
    "doc8",
    "bumpversion",
    "pylint",
    "yapf",
    "zest.releaser",
}
_SETUP_CFG_UNSEEN_PREFIXES = ("mypy-", "coverage:", "bumpversion:", "pylint.", "flake8:")
_SETUP_CFG_DEPENDENCIES = {"install_requires", "python_requires", "setup_requires"}


def ini_affects_tests(
    name: str, before: str | None, after: str | None, *, installs_checked: bool = False
) -> bool:
    """Whether a setup.cfg or tox.ini change touches what tests can see.

    tox.ini counts only for its ``[pytest]`` section. setup.cfg counts for
    ``[tool:pytest]`` and the package's options, not for package metadata or
    other tools' sections; with ``installs_checked``, not for declared
    dependencies either. When either version cannot be read, it is assumed that
    it can.
    """
    if before is None and after is None:
        return True
    # A file added or deleted reads as empty on its missing side.
    old, new = _ini_sections(before or ""), _ini_sections(after or "")
    if old is None or new is None:
        return True
    return _ini_relevant(name, old, installs_checked) != _ini_relevant(name, new, installs_checked)


def _ini_sections(text: str) -> dict[str, dict[str, str]] | None:
    import configparser

    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read_string(text)
    except configparser.Error:
        return None
    return {section: dict(parser.items(section, raw=True)) for section in parser.sections()}


def _ini_relevant(
    name: str, sections: dict[str, dict[str, str]], installs_checked: bool
) -> dict[str, dict[str, str]]:
    if name == "tox.ini":
        return {k: v for k, v in sections.items() if k == "pytest"}
    relevant = {}
    for section, values in sections.items():
        if section in _SETUP_CFG_UNSEEN or section.startswith(_SETUP_CFG_UNSEEN_PREFIXES):
            continue
        if section.startswith("options") and installs_checked:
            values = {
                k: v
                for k, v in values.items()
                if k not in _SETUP_CFG_DEPENDENCIES and section != "options.extras_require"
            }
        relevant[section] = values
    return relevant


# setup() arguments tests cannot see: what package indexes show.
_SETUP_METADATA = {
    "version",
    "description",
    "long_description",
    "long_description_content_type",
    "author",
    "author_email",
    "maintainer",
    "maintainer_email",
    "url",
    "download_url",
    "project_urls",
    "classifiers",
    "keywords",
    "license",
    "license_files",
    "platforms",
}
_SETUP_DEPENDENCIES = {
    "install_requires",
    "python_requires",
    "extras_require",
    "tests_require",
    "setup_requires",
}


def setup_py_affects_tests(
    before: str | None, after: str | None, *, installs_checked: bool = False
) -> bool:
    """Whether a setup.py change touches what tests can see.

    The arguments of ``setup()`` that are package metadata do not count, nor,
    with ``installs_checked``, the declared dependencies; neither does module
    code that only computes them (reading the version from a file). Anything
    else does, and so does a file that cannot be parsed. A file that only calls
    ``setup()``, for tools that ask for one, says nothing: it can come and go.
    """
    if before is None and after is None:
        return True
    old, new = (_setup_shape(text or "", installs_checked) for text in (before, after))
    return old is None or new is None or old != new


def _setup_shape(source: str, installs_checked: bool) -> str | None:
    import ast

    try:
        tree = parse(source)
    except SyntaxError:
        return None
    unseen = _SETUP_METADATA | (_SETUP_DEPENDENCIES if installs_checked else set())
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            called = node.func.attr if isinstance(node.func, ast.Attribute) else None
            called = called or (node.func.id if isinstance(node.func, ast.Name) else None)
            if called == "setup":
                node.keywords = [k for k in node.keywords if k.arg not in unseen]
    body = list(tree.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        body = body[1:]  # the module docstring
    body = [statement for statement in body if not _is_bare_setup(statement)]
    # Module code whose only use was a dropped argument (a version read from a
    # file, a list of requirements) is dropped with it.
    while True:
        reads = [
            {
                n.id
                for n in ast.walk(statement)
                if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Store)
            }
            for statement in body
        ]
        kept = [
            statement
            for index, statement in enumerate(body)
            # What the statement reads itself does not keep it (a with block's handle).
            if not _binds_only_unread(
                statement, set().union(*(r for i, r in enumerate(reads) if i != index))
            )
        ]
        if len(kept) == len(body):
            break
        body = kept
    return "\n".join(ast.dump(statement, include_attributes=False) for statement in body)


def _is_bare_setup(statement: object) -> bool:
    """Whether a statement is ``setup()``, or ``if __name__ == "__main__":`` and it."""
    import ast

    if isinstance(statement, ast.If) and not statement.orelse:
        named = [n.id for n in ast.walk(statement.test) if isinstance(n, ast.Name)]
        return named == ["__name__"] and all(map(_is_bare_setup, statement.body))
    if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Call):
        return False
    call = statement.value
    return ast.unparse(call.func) in ("setup", "setuptools.setup") and not (
        call.args or call.keywords
    )


def _binds_only_unread(statement: object, read: set[str]) -> bool:
    import ast

    if isinstance(statement, ast.Import | ast.ImportFrom):
        bound = {(a.asname or a.name).partition(".")[0] for a in statement.names}
        module = getattr(statement, "module", None) or statement.names[0].name
        return module.partition(".")[0] in ("setuptools", "distutils") and not bound & read
    if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
        return statement.name not in read
    if isinstance(statement, ast.Assign | ast.AnnAssign):
        targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
        if not all(isinstance(t, ast.Name) for t in targets):
            return False
        return all(t.id not in read for t in targets if isinstance(t, ast.Name))
    if isinstance(statement, ast.With):
        # with open("README.md") as handle: readme = handle.read()
        names = [item.optional_vars for item in statement.items if item.optional_vars]
        return all(isinstance(name, ast.Name) and name.id not in read for name in names) and all(
            _binds_only_unread(inner, read) for inner in statement.body
        )
    return False


def pyproject_affects_tests(
    before: str | None, after: str | None, *, installs_checked: bool = False
) -> bool:
    """Whether a pyproject.toml change touches what tests can see.

    Dependencies, the Python version, entry points, the build, packaging and
    pytest's own settings can; package metadata and other tools' settings
    cannot. When either version cannot be read, it is assumed that it can.
    """
    if before is None or after is None:
        return True
    try:
        old, new = tomllib.loads(before), tomllib.loads(after)
    except tomllib.TOMLDecodeError:
        return True
    before_relevant, after_relevant = (
        _relevant(old, installs_checked),
        _relevant(new, installs_checked),
    )
    _ignore_added_markers(before_relevant, after_relevant)
    return before_relevant != after_relevant


def _ignore_added_markers(before: dict[str, Any], after: dict[str, Any]) -> None:
    """A registered pytest marker added changes no existing test: only removing one can."""
    for table in (("tool", "pytest", "ini_options"), ("tool", "pytest")):
        old, new = _table(before, table), _table(after, table)
        if old is None or new is None:
            continue
        old_markers, new_markers = old.get("markers"), new.get("markers")
        if (
            isinstance(old_markers, list)
            and isinstance(new_markers, list)
            and set(map(str, old_markers)) <= set(map(str, new_markers))
        ):
            new["markers"] = old_markers


# Tools whose settings change how the package is built or how pytest runs.
_BUILD_TOOLS = {
    "setuptools",
    "setuptools_scm",
    "setuptools-scm",
    "hatch",
    "poetry",
    "pdm",
    "flit",
    "maturin",
    "scikit-build",
    "scikit-build-core",
    "meson-python",
    "uv",
    "pixi",
}


def _tool_affects_tests(name: str) -> bool:
    """Whether a ``[tool.<name>]`` table can change what the tests see.

    pytest's own settings and its plugins' (``pytest``, ``pytest-asyncio``…)
    and the build tools' can. Other tools' tables (linters, formatters, release
    and sponsor lists) are read by those tools, not by the tests; a test or a
    conftest.py that reads pyproject.toml itself is seen reading it and is
    selected for any change to the file.
    """
    lowered = name.lower()
    if lowered in _OTHER_TOOLS:
        return False
    return "pytest" in lowered or lowered in _BUILD_TOOLS


def tool_settings_changed(before: str | None, after: str | None) -> bool:
    """Whether a pyproject.toml change touches the settings of some tool a run may load.

    Asked for the plugins seen reading the file for their own settings. pytest's
    and the build tools' are ``pyproject_affects_tests``'s to judge.
    """
    if before is None or after is None:
        return True
    try:
        old, new = tomllib.loads(before).get("tool"), tomllib.loads(after).get("tool")
    except tomllib.TOMLDecodeError:
        return True

    def settings(tables: Any) -> Any:
        if not isinstance(tables, dict):
            return tables or {}
        known = _OTHER_TOOLS | _BUILD_TOOLS
        return {name: table for name, table in tables.items() if name.lower() not in known}

    return bool(settings(old) != settings(new))


def _table(data: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any] | None:
    for key in keys:
        value = data.get(key)
        if not isinstance(value, dict):
            return None
        data = value
    return data


def _relevant(data: dict[str, Any], installs_checked: bool = False) -> dict[str, Any]:
    relevant = dict(data)
    left_out = _PROJECT_METADATA | (_PROJECT_DEPENDENCIES if installs_checked else set())
    if isinstance(relevant.get("project"), dict):
        relevant["project"] = {k: v for k, v in relevant["project"].items() if k not in left_out}
    if installs_checked:
        relevant.pop("dependency-groups", None)
        # How to build the package: what got built and installed is compared instead.
        relevant.pop("build-system", None)
    if isinstance(relevant.get("tool"), dict):
        relevant["tool"] = {
            k: v
            for k, v in relevant["tool"].items()
            if _tool_affects_tests(k) and not (installs_checked and k in _DEPENDENCY_TOOLS)
        }
        pytest_table = relevant["tool"].get("pytest")
        if isinstance(pytest_table, dict):
            relevant["tool"]["pytest"] = {
                k: dict(v) if isinstance(v, dict) else v for k, v in pytest_table.items()
            }
        poetry = relevant["tool"].get("poetry")
        if isinstance(poetry, dict):
            skip = _POETRY_METADATA | (_POETRY_DEPENDENCIES if installs_checked else set())
            relevant["tool"]["poetry"] = {k: v for k, v in poetry.items() if k not in skip}
        for table in _SOURCE_ARCHIVE:
            _leave_out(relevant["tool"], table)
        if not relevant["tool"]:
            del relevant["tool"]
    return relevant


# What goes into the archive of the sources: nothing the tests import is made from it.
_SOURCE_ARCHIVE = (("flit", "sdist"), ("hatch", "build", "targets", "sdist"))


def _leave_out(data: dict[str, Any], keys: tuple[str, ...]) -> None:
    """Drop the table at ``keys``, and those left empty above it, from copies of them."""
    first, *rest = keys
    if first not in data:
        return
    if rest and isinstance(data[first], dict):
        data[first] = dict(data[first])
        _leave_out(data[first], tuple(rest))
    if not rest or data[first] == {}:
        del data[first]


def conftest_scopes(changes: Iterable[ChangedFile]) -> dict[PurePosixPath, str]:
    """Directories whose tests are affected by a changed ``conftest.py``.

    pytest applies a ``conftest.py`` to every test in its directory and the
    directories below it.
    """
    scopes: dict[PurePosixPath, str] = {}
    for change in changes:
        for path in filter(None, (change.path, change.old_path)):
            file = PurePosixPath(path)
            if file.name == "conftest.py":
                scopes[file.parent] = path
    return scopes


def is_in_scope(test_path: str, directory: PurePosixPath) -> bool:
    return directory == PurePosixPath(".") or PurePosixPath(test_path).is_relative_to(directory)
