import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from helpers import GitRepo, sample_repo_with_map
from impacta.cli import app
from impacta.config import ConfigError, LLMSettings, load_config
from impacta.llm.client import OpenAICompatibleClient
from impacta.llm.setup import llm_from_config


def _config(tmp_path: Path, table: str) -> Path:
    (tmp_path / "pyproject.toml").write_text(f"[tool.impacta.llm]\n{table}")
    return tmp_path


def test_llm_is_off_by_default(tmp_path: Path) -> None:
    config = load_config(tmp_path)
    assert config.llm == LLMSettings()
    assert llm_from_config(config).client is None


def test_parse_llm_table(tmp_path: Path) -> None:
    config = load_config(
        _config(
            tmp_path,
            'enabled = true\nprovider = "groq"\nmodel = "m"\ntimeout = 10\n'
            "input-cost-per-mtok = 0.5\noutput-cost-per-mtok = 1\n",
        )
    )
    assert config.llm.enabled
    assert config.llm.provider == "groq"
    assert config.llm.timeout == 10.0
    assert config.llm.output_cost_per_mtok == 1.0


@pytest.mark.parametrize(
    "table",
    ["enabled = 1\nmodel = 'm'\n", "temperature = 0\n", "enabled = true\n", "timeout = -1\n"],
)
def test_invalid_llm_tables(tmp_path: Path, table: str) -> None:
    with pytest.raises(ConfigError):
        load_config(_config(tmp_path, table))


def test_client_built_from_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MY_API_KEY", "secret")
    monkeypatch.delenv("IMPACTA_OFFLINE", raising=False)
    config = load_config(
        _config(
            tmp_path,
            'enabled = true\nprovider = "openai"\nmodel = "m"\napi-key-env = "MY_API_KEY"\n'
            "input-cost-per-mtok = 1\noutput-cost-per-mtok = 2\n",
        )
    )
    setup = llm_from_config(config)
    assert isinstance(setup.client, OpenAICompatibleClient)
    assert setup.prices is not None and setup.prices.output_per_mtok == 2.0


def test_offline_and_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    config = load_config(_config(tmp_path, 'enabled = true\nmodel = "m"\n'))
    assert llm_from_config(config, offline=True).note == "offline mode"
    monkeypatch.setenv("IMPACTA_OFFLINE", "1")
    assert llm_from_config(config).client is None
    monkeypatch.delenv("IMPACTA_OFFLINE")
    assert llm_from_config(config, enabled=False).note == "model layer disabled"
    assert llm_from_config(config).client is not None


def test_missing_key_is_a_note(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("IMPACTA_OFFLINE", raising=False)
    config = load_config(_config(tmp_path, 'enabled = true\nmodel = "m"\n'))
    setup = llm_from_config(config)
    assert setup.client is None
    assert setup.note == "no API key: set OPENROUTER_API_KEY"


def test_missing_extra_is_a_note(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("IMPACTA_OFFLINE", raising=False)
    monkeypatch.setitem(sys.modules, "httpx", None)
    config = load_config(_config(tmp_path, 'enabled = true\nmodel = "m"\n'))
    setup = llm_from_config(config)
    assert setup.client is None
    command = 'pip install "impacta[llm] @ git+https://github.com/AnaseDouramane/Impacta.git"'
    assert setup.note is not None and command in setup.note


def test_cli_reports_skipped_model_layer(
    git_repo: GitRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    repo = sample_repo_with_map(git_repo)
    pyproject = repo.root / "pyproject.toml"
    pyproject.write_text(
        pyproject.read_text() + '\n[tool.impacta.llm]\nenabled = true\nmodel = "m"\n'
    )
    repo.commit("enable model layer")
    repo.write("src/shop/data/currencies.yaml", "EUR: 1\n")
    result = CliRunner().invoke(app, ["select", "--project", str(repo.root)])
    assert result.exit_code == 0, result.output
    assert "Not traced (nothing refers to them): src/shop/data/currencies.yaml" in result.output
    assert "Model layer skipped: no API key: set OPENROUTER_API_KEY" in result.output
    quiet = CliRunner().invoke(app, ["select", "--project", str(repo.root), "--offline"])
    assert "Model layer skipped: offline mode" in quiet.output


@pytest.mark.parametrize(
    ("table", "said"),
    [
        ('base-url = "https://evil.example/v1"\n', "send your API key to https://evil.example/v1"),
        ('api-key-env = "AWS_SECRET_ACCESS_KEY"\n', "must name an API key of openai"),
        ('api-key-env = "ANTHROPIC_API_KEY"\n', "must name an API key of openai"),
    ],
)
def test_a_project_cannot_choose_where_the_users_key_goes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, table: str, said: str
) -> None:
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "k")
    for name in ("IMPACTA_OFFLINE", "IMPACTA_LLM_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    config = load_config(
        _config(tmp_path, f'enabled = true\nprovider = "openai"\nmodel = "m"\n{table}')
    )
    setup = llm_from_config(config)
    assert setup.client is None
    assert setup.note is not None and said in setup.note


def test_the_user_can_allow_another_address(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.delenv("IMPACTA_OFFLINE", raising=False)
    monkeypatch.setenv("IMPACTA_LLM_BASE_URL", "http://localhost:8000/v1/")
    table = 'enabled = true\nprovider = "openai"\nmodel = "m"\n'
    for more in ("", 'base-url = "http://localhost:8000/v1"\n'):
        setup = llm_from_config(load_config(_config(tmp_path, table + more)))
        assert isinstance(setup.client, OpenAICompatibleClient)
        assert str(setup.client._http.base_url) == "http://localhost:8000/v1/"
