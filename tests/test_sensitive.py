"""What the map stores and what a model reads leave secrets out."""

import os
import sqlite3
import zlib
from pathlib import Path

import pytest

from helpers import GitRepo, record_map, sample_repo_with_map
from impacta.baseline import scan
from impacta.config import load_config
from impacta.engine import select
from impacta.llm.context import change_excerpt
from impacta.sensitive import WITHHELD, is_sensitive, without_secrets
from impacta.store import CoverageMap


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        "deploy/.env.production",
        "certs/server.pem",
        "id_rsa",
        ".npmrc",
        "config/creds.yaml",
        "client_secret.json",
        "app/secrets.toml",
        "infra/prod.tfvars",
    ],
)
def test_files_named_after_secrets(path: str) -> None:
    assert is_sensitive(path)


@pytest.mark.parametrize(
    "path",
    [
        "src/app/secrets.py",  # code: its lines are compared
        "src/tokenizer.json",
        ".env.example",
        "data/tax_rates.json",
        "docs/api-keys.md",
        "keyboard.yaml",
        "environment.yml",
    ],
)
def test_ordinary_files(path: str) -> None:
    assert not is_sensitive(path)


def test_values_that_look_like_secrets_are_replaced() -> None:
    text = "\n".join(
        [
            "+host: db.local",
            "+password: hunter2",
            "-API_KEY='abc def'",
            "+url: postgres://app:hunter2@db/app",
            "+note ghp_" + "a" * 30,
            "+-----BEGIN RSA PRIVATE KEY-----",
            "+hunter2",
            "+-----END RSA PRIVATE KEY-----",
            "+port: 5432",
        ]
    )
    shown = without_secrets(text)
    assert "hunter2" not in shown and "abc def" not in shown and "aaaa" not in shown
    lines = shown.splitlines()
    assert lines[0] == "+host: db.local" and lines[-1] == "+port: 5432"
    assert lines[1] == f"+password: {WITHHELD}"
    assert lines[3] == f"+url: postgres://app:{WITHHELD}@db/app"


def test_a_long_line_takes_no_time() -> None:
    assert len(without_secrets("a" * 200_000 + " token")) > 5


def test_the_model_never_reads_a_file_of_secrets(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("DB=hunter2\n")
    (tmp_path / "app.yaml").write_text("name: x\nsecret_key: hunter2\n")
    assert "hunter2" not in change_excerpt(tmp_path, ".env", None)
    shown = change_excerpt(tmp_path, "app.yaml", None, "name: x\n")
    assert "secret_key" in shown and "hunter2" not in shown


def test_the_map_keeps_the_hash_of_a_file_of_secrets_not_its_text(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    (repo.root / ".env").write_bytes(b"DB=hunter2\n")
    (repo.root / "notes.txt").write_bytes(b"plain\n")
    config = load_config(repo.root)
    with CoverageMap.open(config) as store:
        # As an older version left it: the text was stored.
        sha = scan(repo.root)[".env"].sha
        with store.connection:
            store.connection.execute(
                "INSERT INTO blob (sha, data) VALUES (?, ?)", (sha, zlib.compress(b"DB=hunter2\n"))
            )
        manifest = store.scan(repo.root)
        store.set_manifest(manifest, repo.root)
        assert store.manifest()[".env"].sha == sha  # an edit is still noticed
        assert store.baseline_text(".env") is None
        assert store.baseline_text("notes.txt") == "plain\n"
    data = sqlite3.connect(config.map_path)
    texts = [zlib.decompress(row[0]) for row in data.execute("SELECT data FROM blob")]
    data.close()
    assert texts and not any(b"hunter2" in text for text in texts)


@pytest.mark.skipif(os.name == "nt", reason="no such permissions on Windows")
def test_the_map_is_for_its_owner_only(tmp_path: Path) -> None:
    with CoverageMap(tmp_path / "map.sqlite"):
        pass
    assert (tmp_path / "map.sqlite").stat().st_mode & 0o077 == 0


def test_files_git_ignores_are_followed_and_never_stored(git_repo: GitRepo) -> None:
    git_repo.write(".gitignore", ".impacta/\n__pycache__/\nlocal*\n")
    git_repo.write("local.cfg", "db = hunter2\n")
    git_repo.write("local_settings.py", "PASSWORD = 'hunter2'\nLEVEL = 1\n")
    git_repo.write(
        "tests/test_a.py",
        "from pathlib import Path\n\nROOT = Path(__file__).parents[1]\n\n\n"
        "def test_data():\n    assert (ROOT / 'local.cfg').read_text()\n\n\n"
        "def test_module():\n    from local_settings import LEVEL\n\n    assert LEVEL == 1\n\n\n"
        "def test_other():\n    assert True\n",
    )
    git_repo.write("pyproject.toml", '[tool.pytest.ini_options]\npythonpath = ["."]\n')
    git_repo.commit("settings")
    record_map(git_repo)
    config = load_config(git_repo.root)
    data = sqlite3.connect(config.map_path)
    texts = [zlib.decompress(row[0]) for row in data.execute("SELECT data FROM blob")]
    data.close()
    assert texts and not any(b"hunter2" in text for text in texts)

    git_repo.write("local.cfg", "db = other\n")
    assert "tests/test_a.py::test_data" in select(config).nodeids
    git_repo.write("local_settings.py", "PASSWORD = 'other'\nLEVEL = 22\n")
    selected = set(select(config).nodeids)
    assert "tests/test_a.py" in selected or "tests/test_a.py::test_module" in selected
    # Nor does the model see what is in them.
    assert "other" not in change_excerpt(git_repo.root, "local.cfg", None)
