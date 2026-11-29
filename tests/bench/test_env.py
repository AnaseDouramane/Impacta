from pathlib import Path

import pytest

from helpers import GitRepo
from impacta_bench.env import BenchError, checkout, prepare, run
from impacta_bench.manifest import RepoSpec


@pytest.fixture
def upstream(git_repo: GitRepo) -> tuple[GitRepo, str]:
    git_repo.write(
        "pyproject.toml",
        '[project]\nname = "tiny"\nversion = "0"\n\n'
        '[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n',
    )
    git_repo.write("src/tiny/__init__.py", "def one() -> int:\n    return 1\n")
    git_repo.write(
        "tests/test_tiny.py",
        "from tiny import one\n\n\ndef test_one() -> None:\n    assert one() == 1\n",
    )
    sha = git_repo.commit("tiny package")
    return git_repo, sha


def test_prepare_clones_installs_and_reuses(upstream: tuple[GitRepo, str], tmp_path: Path) -> None:
    repo, sha = upstream
    spec = RepoSpec(name="tiny", url=str(repo.root), ref=sha, install=("pytest",))
    env = prepare(spec, tmp_path / "work")
    assert (env.root / "src/tiny/__init__.py").is_file()
    output = run([env.python, "-c", "import tiny, impacta; print(tiny.one())"])
    assert output.strip() == "1"
    # Second call reuses the clone and the environment.
    marker = tmp_path / "work/tiny/installed.txt"
    stamp = marker.stat().st_mtime_ns
    assert prepare(spec, tmp_path / "work").python == env.python
    assert marker.stat().st_mtime_ns == stamp


def test_checkout_discards_local_changes(upstream: tuple[GitRepo, str], tmp_path: Path) -> None:
    repo, sha = upstream
    env = prepare(RepoSpec(name="tiny", url=str(repo.root), ref=sha), tmp_path / "work")
    (env.root / "src/tiny/__init__.py").write_text("broken")
    (env.root / "scratch.py").write_text("x = 1\n")
    checkout(env.root, sha)
    assert "return 1" in (env.root / "src/tiny/__init__.py").read_text()
    assert not (env.root / "scratch.py").exists()


def test_run_reports_failures() -> None:
    with pytest.raises(BenchError, match="failed"):
        run(["git", "definitely-not-a-command"])
