import pytest

from helpers import GitRepo
from impacta_bench.env import RepoEnv, prepare
from impacta_bench.manifest import RepoSpec

CALC_V1 = """\
def add(a: int, b: int) -> int:
    return a + b


def is_positive(n: int) -> bool:
    return n > 0


def clamp(n: int, low: int, high: int) -> int:
    if n < low:
        return low
    if n > high:
        return high
    return n
"""

CALC_V2 = CALC_V1.replace("    return a + b\n", "    total = a + b\n    return total\n")


@pytest.fixture
def tiny_project(git_repo: GitRepo) -> GitRepo:
    """A small library with two commits: the second edits ``add``."""
    git_repo.write(
        "pyproject.toml",
        '[project]\nname = "calc"\nversion = "0"\n\n'
        '[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n',
    )
    git_repo.write(".gitignore", "__pycache__/\n")
    git_repo.write("src/calc/__init__.py", "")
    git_repo.write("src/calc/ops.py", CALC_V1)
    git_repo.write(
        "tests/test_add.py",
        "from calc.ops import add\n\n\ndef test_add() -> None:\n    assert add(2, 3) == 5\n",
    )
    git_repo.write(
        "tests/test_checks.py",
        "from calc.ops import clamp, is_positive\n\n\n"
        "def test_positive() -> None:\n"
        "    assert is_positive(1)\n"
        "    assert not is_positive(0)\n\n\n"
        "def test_clamp() -> None:\n"
        "    assert clamp(5, 0, 3) == 3\n"
        "    assert clamp(-1, 0, 3) == 0\n",
    )
    git_repo.commit("calc")
    git_repo.write("src/calc/ops.py", CALC_V2)
    git_repo.commit("name the sum")
    return git_repo


@pytest.fixture
def tiny_env(tiny_project: GitRepo, tmp_path_factory: pytest.TempPathFactory) -> RepoEnv:
    spec = RepoSpec(
        name="calc", url=str(tiny_project.root), ref=tiny_project.git("rev-parse", "HEAD")
    )
    return prepare(spec, tmp_path_factory.mktemp("work"))
