from pathlib import Path

import pytest

from impacta.config import Config, ConfigError, find_project_root, load_config


def _write_pyproject(directory: Path, body: str) -> None:
    (directory / "pyproject.toml").write_text(body, encoding="utf-8")


def test_defaults_without_tool_table(tmp_path: Path) -> None:
    _write_pyproject(tmp_path, '[project]\nname = "demo"\n')
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    config = load_config(tmp_path)
    assert config == Config(root=tmp_path.resolve())
    assert config.store_path == tmp_path.resolve() / ".impacta"
    assert config.map_path == tmp_path.resolve() / ".impacta" / "map.sqlite"


def test_defaults_without_pyproject(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    config = load_config(tmp_path)
    assert config.root == tmp_path.resolve()
    assert config.test_paths == ("tests",)


def test_a_test_folder_is_the_default_test_path(tmp_path: Path) -> None:
    (tmp_path / "test").mkdir()
    assert load_config(tmp_path).test_paths == ("test",)


def test_flat_layout_defaults_to_the_project_root(tmp_path: Path) -> None:
    _write_pyproject(tmp_path, '[project]\nname = "demo"\n')
    config = load_config(tmp_path)
    assert config.source_paths == (".",)
    assert config.test_paths == (".",)


def test_named_environment_gets_its_own_map(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_pyproject(tmp_path, "[tool.impacta]\ncheck-environment = false\n")
    monkeypatch.setenv("IMPACTA_ENV", "py312")
    config = load_config(tmp_path)
    assert not config.check_environment
    assert config.map_path.name == "map-py312.sqlite"


def test_reads_tool_impacta_table(tmp_path: Path) -> None:
    _write_pyproject(
        tmp_path,
        """
[tool.impacta]
source-paths = ["lib"]
test-paths = ["tests", "integration"]
ignore = ["docs/**"]
always-run = ["tests/test_smoke.py"]
store-dir = ".cache/impacta"
""",
    )
    config = load_config(tmp_path)
    assert config.source_paths == ("lib",)
    assert config.test_paths == ("tests", "integration")
    assert config.ignore == ("docs/**",)
    assert config.always_run == ("tests/test_smoke.py",)
    assert config.store_path == tmp_path.resolve() / ".cache" / "impacta"


def test_finds_root_from_nested_directory(tmp_path: Path) -> None:
    _write_pyproject(tmp_path, "[tool.impacta]\ntest-paths = ['checks']\n")
    nested = tmp_path / "src" / "pkg"
    nested.mkdir(parents=True)
    assert find_project_root(nested) == tmp_path.resolve()
    assert load_config(nested).test_paths == ("checks",)


def test_sample_project_loads_with_defaults(sample_project: Path) -> None:
    config = load_config(sample_project / "src" / "shop")
    assert config.root == sample_project.resolve()
    assert config.source_paths == ("src",)


def test_unknown_key_is_rejected(tmp_path: Path) -> None:
    _write_pyproject(tmp_path, "[tool.impacta]\ntest-dirs = ['tests']\n")
    with pytest.raises(ConfigError, match="unknown key"):
        load_config(tmp_path)


@pytest.mark.parametrize(
    "body",
    [
        "[tool.impacta]\ntest-paths = 'tests'\n",
        "[tool.impacta]\nignore = [1, 2]\n",
        "[tool.impacta]\nstore-dir = ''\n",
    ],
)
def test_invalid_types_are_rejected(tmp_path: Path, body: str) -> None:
    _write_pyproject(tmp_path, body)
    with pytest.raises(ConfigError):
        load_config(tmp_path)


def test_invalid_toml_is_reported(tmp_path: Path) -> None:
    _write_pyproject(tmp_path, "[tool.impacta\n")
    with pytest.raises(ConfigError, match="invalid TOML"):
        load_config(tmp_path)


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("pytest.ini", "[pytest]\ntestpaths = testing\n"),
        ("tox.ini", "[pytest]\ntestpaths = testing other\n"),
        ("setup.cfg", "[tool:pytest]\ntestpaths =\n    testing\n"),
        ("pyproject.toml", '[tool.pytest.ini_options]\ntestpaths = ["testing"]\n'),
        ("pyproject.toml", '[tool.pytest]\ntestpaths = ["testing"]\n'),
    ],
)
def test_test_paths_default_to_pytests_testpaths(tmp_path: Path, name: str, content: str) -> None:
    (tmp_path / "testing").mkdir()
    (tmp_path / "tests").mkdir()  # pytest's setting wins over the conventional name
    (tmp_path / name).write_text(content, encoding="utf-8")
    assert load_config(tmp_path).test_paths == ("testing",)
