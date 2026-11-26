from pathlib import Path

import pytest

from impacta.config import Config, ConfigError, find_project_root, load_config


def _write_pyproject(directory: Path, body: str) -> None:
    (directory / "pyproject.toml").write_text(body, encoding="utf-8")


def test_defaults_without_tool_table(tmp_path: Path) -> None:
    _write_pyproject(tmp_path, '[project]\nname = "demo"\n')
    config = load_config(tmp_path)
    assert config == Config(root=tmp_path.resolve())
    assert config.store_path == tmp_path.resolve() / ".impacta"


def test_defaults_without_pyproject(tmp_path: Path) -> None:
    config = load_config(tmp_path)
    assert config.root == tmp_path.resolve()
    assert config.test_paths == ("tests",)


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
