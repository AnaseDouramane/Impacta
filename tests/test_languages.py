import dataclasses
import sys
import threading
from collections.abc import Iterable, Sequence
from pathlib import Path, PurePosixPath

import pytest

from helpers import GitRepo, edit_line, sample_repo_with_map
from impacta import languages
from impacta.config import Config, ConfigError, load_config
from impacta.engine import select
from impacta.git import ChangedFile
from impacta.graph import DependencyGraph
from impacta.languages import Analysis, ContentPair, Language, get_language, language_for
from impacta.languages.python import PythonLanguage
from impacta.results import CoverageRun
from impacta.store import CoverageSnapshot


class MinimalLanguage(Language):
    """Python through the required methods only, as a new language would start."""

    name = "minimal"

    def __init__(self) -> None:
        self.python = PythonLanguage()

    def source_files(self, root: Path, directories: Iterable[str]) -> list[PurePosixPath]:
        return self.python.source_files(root, directories)

    def test_files(self, root: Path, test_paths: Iterable[str]) -> list[PurePosixPath]:
        return self.python.test_files(root, test_paths)

    def is_test_file(self, path: PurePosixPath) -> bool:
        return self.python.is_test_file(path)

    def module_for_path(self, path: str, config: Config) -> str | None:
        return self.python.module_for_path(path, config)

    def analyze(self, config: Config, *, cache: bool = True) -> Analysis:
        return MinimalAnalysis(self, config)

    def run_with_coverage(
        self,
        config: Config,
        tests: Sequence[str] = (),
        *,
        runner: str = sys.executable,
        args: Sequence[str] = (),
        timeout: float | None = None,
        cancel: threading.Event | None = None,
    ) -> CoverageRun:
        return self.python.run_with_coverage(config, tests, runner=runner, args=args)

    def read_coverage(self, run: CoverageRun, config: Config) -> CoverageSnapshot:
        return self.python.read_coverage(run, config)

    def runs_whole_suite(self, args: Sequence[str]) -> bool:
        return self.python.runs_whole_suite(args)

    def is_rule_file(self, path: str) -> bool:
        return self.python.is_rule_file(path)

    def full_suite_reasons(
        self, changes: Iterable[ChangedFile], contents: ContentPair | None = None
    ) -> list[str]:
        return self.python.full_suite_reasons(changes, contents)


class MinimalAnalysis(Analysis):
    def __init__(self, language: MinimalLanguage, config: Config) -> None:
        self.language = language
        self.config = config
        self.python = language.python.analyze(config, cache=False)

    @property
    def graph(self) -> DependencyGraph:
        return self.python.graph

    def reach_of_test_file(self, test_file: PurePosixPath) -> set[str]:
        return self.python.reach_of_test_file(test_file)


def write_pyproject(root: Path, table: str) -> None:
    (root / "pyproject.toml").write_text(f"[tool.impacta]\n{table}", encoding="utf-8")


@pytest.fixture
def minimal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(languages, "_LANGUAGES", dict(languages._LANGUAGES))
    monkeypatch.setattr(languages, "_INSTANCES", {})
    languages.register("minimal", MinimalLanguage)


def test_python_is_the_default(tmp_path: Path) -> None:
    config = load_config(tmp_path)
    assert config.language == "python"
    assert isinstance(language_for(config), PythonLanguage)
    assert get_language("python") is get_language("python")


def test_an_unknown_language_is_refused(tmp_path: Path) -> None:
    write_pyproject(tmp_path, 'language = "cobol"\n')
    with pytest.raises(ConfigError, match=r"unknown language 'cobol'\. Supported: python"):
        load_config(tmp_path)
    with pytest.raises(KeyError, match="cobol"):
        get_language("cobol")


@pytest.mark.usefixtures("minimal")
def test_a_registered_language_can_be_configured(tmp_path: Path) -> None:
    write_pyproject(tmp_path, 'language = "minimal"\n')
    config = load_config(tmp_path)
    assert isinstance(language_for(config), MinimalLanguage)


@pytest.mark.usefixtures("minimal")
def test_the_required_methods_are_enough_for_the_engine(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    config = dataclasses.replace(load_config(repo.root), language="minimal")
    edit_line(repo.root / "src/shop/discounts.py", 9, "    return max(1, cents - to_cents(amount))")
    # The coverage map answers line changes whatever the language.
    assert select(config).nodeids == ["tests/test_discounts.py::test_apply_fixed_never_negative"]


@pytest.mark.usefixtures("minimal")
def test_without_the_optional_analyses_the_graph_decides(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    edit_line(repo.root / "src/shop/discounts.py", 1, "from .money import format_price as to_cents")
    python = select(load_config(repo.root))
    minimal = select(dataclasses.replace(load_config(repo.root), language="minimal"))
    # Python follows the rebound name to the one test that reads it.
    assert python.nodeids == ["tests/test_discounts.py::test_apply_fixed_never_negative"]
    # A language without that analysis is less precise, never less safe.
    assert all(
        nodeid in minimal.nodeids or nodeid.split("::", 1)[0] in minimal.nodeids
        for nodeid in python.nodeids
    )
    assert "src/shop/discounts.py" in minimal.fallback_files
    assert len(minimal.nodeids) > len(python.nodeids)
