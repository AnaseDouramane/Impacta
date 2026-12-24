"""Test files the suite's own configuration keeps out of the run."""

import os
import subprocess
import sys
from pathlib import Path

from helpers import GitRepo


def _env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith(("IMPACTA_", "PYTEST_XDIST"))}


def _run(root: Path, *command: str) -> str:
    out = subprocess.run(
        [sys.executable, "-m", *command], cwd=root, capture_output=True, text=True, env=_env()
    )
    return " ".join((out.stdout + out.stderr).split())


def test_files_pytest_does_not_collect_are_never_selected(git_repo: GitRepo) -> None:
    # marshmallow keeps its mypy test cases out with norecursedirs: they are
    # type-checked, and collecting them fails.
    git_repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    git_repo.write(
        "pyproject.toml",
        "[project]\nname = 'shop'\nversion = '0'\n\n"
        "[tool.pytest.ini_options]\ntestpaths = ['tests']\npythonpath = ['src']\n"
        "norecursedirs = ['tests/typing_cases']\n",
    )
    git_repo.write("src/shop/__init__.py", "def total(a, b):\n    return a + b\n")
    git_repo.write(
        "tests/test_shop.py",
        "from shop import total\n\n\ndef test_total():\n    assert total(1, 2) == 3\n",
    )
    case = "from shop import total\n\n\ndef test_typing():\n    total(1, 2)\n"
    git_repo.write("tests/typing_cases/test_cases.py", case + "reveal_type(total)\n")
    git_repo.commit("shop")
    root = git_repo.root
    assert "1 passed" in _run(root, "pytest", "-q", "-p", "no:cacheprovider", "--impacta")

    (root / "tests/typing_cases/test_cases.py").write_text(case + "reveal_type(total)  # int\n")
    source = root / "src/shop/__init__.py"
    source.write_text(source.read_text().replace("a + b", "b + a"))
    found = _run(root, "impacta", "select")
    assert "tests/test_shop.py::test_total" in found
    assert "test_cases.py::test_typing" not in found
    run = _run(root, "pytest", "-q", "-p", "no:cacheprovider", "--impacta")
    assert "1 passed" in run
    assert "error" not in run


def test_a_new_file_in_a_folder_pytest_skips_is_never_selected(git_repo: GitRepo) -> None:
    git_repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    git_repo.write(
        "pyproject.toml",
        "[project]\nname = 'shop'\nversion = '0'\n\n"
        "[tool.pytest.ini_options]\ntestpaths = ['tests']\npythonpath = ['src']\n"
        'norecursedirs = ".git tests/typing_cases"\n',
    )
    git_repo.write("src/shop/__init__.py", "def total(a, b):\n    return a + b\n")
    git_repo.write(
        "tests/test_shop.py",
        "from shop import total\n\n\ndef test_total():\n    assert total(1, 2) == 3\n",
    )
    git_repo.commit("shop")
    root = git_repo.root
    assert "1 passed" in _run(root, "pytest", "-q", "-p", "no:cacheprovider", "--impacta")

    (root / "tests/typing_cases").mkdir()
    (root / "tests/typing_cases/test_cases.py").write_text(
        "from shop import total\n\n\ndef test_typing():\n    total(1, 2)\n\n\nreveal_type(total)\n"
    )
    found = _run(root, "impacta", "select")
    assert "test_cases.py" not in found.split("Not traced")[0]
    run = _run(root, "pytest", "-q", "-p", "no:cacheprovider", "--impacta")
    assert "error" not in run


def test_a_conftest_change_does_not_select_files_pytest_skips(git_repo: GitRepo) -> None:
    git_repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    git_repo.write(
        "pyproject.toml",
        "[project]\nname = 'shop'\nversion = '0'\n\n"
        "[tool.pytest.ini_options]\ntestpaths = ['tests']\npythonpath = ['.']\n"
        "norecursedirs = ['tests/typing_cases']\n",
    )
    git_repo.write("tests/__init__.py", "")
    git_repo.write("tests/base.py", "LIMIT = 1\n")
    git_repo.write("tests/conftest.py", "from tests.base import LIMIT\n\nSHOWN = LIMIT\n")
    git_repo.write("tests/test_shop.py", "def test_total():\n    assert True\n")
    git_repo.write("tests/typing_cases/test_cases.py", "def test_typing():\n    reveal_type(1)\n")
    git_repo.commit("shop")
    root = git_repo.root
    assert "1 passed" in _run(root, "pytest", "-q", "-p", "no:cacheprovider", "--impacta")
    # Both ways a conftest.py widens the selection: through a helper, and itself.
    for path, content in (
        ("tests/base.py", "import os\n\nLIMIT = len(os.sep)\n"),
        ("tests/conftest.py", "import os\n\nSHOWN = os.sep\nprint(SHOWN)\n"),
    ):
        (root / path).write_text(content)
        found = _run(root, "impacta", "select")
        assert "tests/test_shop.py" in found
        assert "test_cases.py" not in found
        assert "1 passed" in _run(root, "pytest", "-q", "-p", "no:cacheprovider", "--impacta")


def test_a_file_its_conftest_no_longer_ignores_is_selected(git_repo: GitRepo) -> None:
    git_repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    git_repo.write(
        "pyproject.toml",
        "[project]\nname = 'shop'\nversion = '0'\n\n"
        "[tool.pytest.ini_options]\ntestpaths = ['tests']\n",
    )
    git_repo.write("tests/conftest.py", "collect_ignore = ['test_late.py']\n")
    git_repo.write("tests/test_shop.py", "def test_total():\n    assert True\n")
    git_repo.write("tests/test_late.py", "def test_late():\n    assert True\n")
    git_repo.commit("shop")
    root = git_repo.root
    assert "1 passed" in _run(root, "pytest", "-q", "-p", "no:cacheprovider", "--impacta")
    (root / "tests/conftest.py").write_text("collect_ignore = []\n")
    assert "2 passed" in _run(root, "pytest", "-q", "-p", "no:cacheprovider", "--impacta")


def test_folders_pytest_skips() -> None:
    from impacta.engine import runner_skips

    assert runner_skips("tests/mypy_cases/test_a.py", ("tests/mypy_cases",))
    assert runner_skips("pkg/tests/mypy_cases/test_a.py", ("tests/mypy_cases",))
    assert runner_skips("tests/build/test_a.py", ("build",))
    assert runner_skips("tests/.hidden/test_a.py", (".*",))
    assert not runner_skips("tests/test_a.py", ("build", ".*"))
    assert not runner_skips("tests/test_a.py", ("tests",), ("tests",))  # named, so searched


def test_test_files_named_by_python_files(tmp_path: Path) -> None:
    # pytest's own suite collects every module of testing/python/ (python_files).
    from impacta import discovery
    from impacta.config import load_config

    (tmp_path / "pyproject.toml").write_text(
        "[tool.pytest]\npython_files = ['test_*.py', 'check_*.py', 'testing/python/*.py']\n"
    )
    (tmp_path / "testing").mkdir()
    config = load_config(tmp_path)
    assert config.test_files == ("test_*.py", "check_*.py", "testing/python/*.py")
    try:
        discovery.use_test_files(config.test_files)
        assert discovery.is_test_file(Path("testing/python/integration.py"))
        assert discovery.is_test_file(Path("tests/check_api.py"))
        assert discovery.is_test_file(Path("tests/test_api.py"))
        assert not discovery.is_test_file(Path("tests/api_test.py"))
        assert not discovery.is_test_file(Path("testing/conftest_helpers.py"))
    finally:
        discovery.use_test_files(())
    assert discovery.is_test_file(Path("tests/api_test.py"))


def test_tests_found_by_name_in_a_file_the_suite_leaves_out_are_not_selected(
    git_repo: GitRepo,
) -> None:
    # click leaves its 30,000-iteration stress tests out with --ignore; a
    # changed constant, followed by name, reached them all the same.
    git_repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    git_repo.write(
        "pyproject.toml",
        "[project]\nname = 'shop'\nversion = '0'\n\n"
        "[tool.pytest.ini_options]\ntestpaths = ['tests']\npythonpath = ['src']\n"
        "addopts = '--ignore=tests/test_stress.py'\n",
    )
    git_repo.write("src/shop/__init__.py", "RATE = 2\n\n\ndef total(a):\n    return a * RATE\n")
    git_repo.write(
        "tests/test_shop.py",
        "from shop import RATE, total\n\n\ndef test_total():\n    assert total(1) == RATE\n",
    )
    git_repo.write(
        "tests/test_stress.py",
        "from shop import RATE\n\n\ndef test_stress():\n    assert RATE\n",
    )
    git_repo.commit("shop")
    root = git_repo.root
    assert "1 passed" in _run(root, "pytest", "-q", "-p", "no:cacheprovider", "--impacta")

    source = root / "src/shop/__init__.py"
    source.write_text(source.read_text().replace("RATE = 2", "RATE = 3"))
    found = _run(root, "impacta", "select")
    assert "tests/test_shop.py::test_total" in found
    assert "test_stress" not in found


def test_a_new_data_file_runs_its_new_case_only(git_repo: GitRepo) -> None:
    # pylint's functional tests: one case per data file, named after it.
    git_repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    git_repo.write(
        "pyproject.toml",
        "[project]\nname = 'shop'\nversion = '0'\n\n"
        "[tool.pytest.ini_options]\ntestpaths = ['tests']\npythonpath = ['src']\n",
    )
    git_repo.write("src/shop/__init__.py", "def size(text):\n    return len(text)\n")
    git_repo.write(
        "tests/test_cases.py",
        "from pathlib import Path\n\nimport pytest\n\nfrom shop import size\n\n"
        "CASES = sorted((Path(__file__).parent / 'cases').glob('*.txt'))\n\n\n"
        "@pytest.mark.parametrize('case', CASES, ids=[c.stem for c in CASES])\n"
        "def test_case(case):\n    assert size(case.read_text()) >= 0\n",
    )
    for name in ("alpha", "beta", "gamma"):
        git_repo.write(f"tests/cases/{name}.txt", name)
    git_repo.commit("shop")
    root = git_repo.root
    assert "3 passed" in _run(root, "pytest", "-q", "-p", "no:cacheprovider", "--impacta")

    (root / "tests/cases/delta_new.txt").write_text("delta")
    run = _run(root, "pytest", "-v", "-p", "no:cacheprovider", "--impacta")
    assert "test_case[delta_new] PASSED" in run
    assert "1 passed" in run, run


def test_a_file_outside_the_test_paths_is_not_loaded(git_repo: GitRepo) -> None:
    # Another package of a monorepo, whose tests need what is not installed here.
    git_repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    git_repo.write(
        "pyproject.toml",
        "[project]\nname = 'shop'\nversion = '0'\n\n"
        "[tool.pytest.ini_options]\ntestpaths = ['core/tests']\n",
    )
    git_repo.write("core/tests/test_core.py", "LIMIT = 1\n\n\ndef test_core():\n    assert LIMIT\n")
    other = "other/tests/test_other.py"
    git_repo.write(other, "import missing\n\n\ndef test_other():\n    assert missing\n")
    git_repo.commit("shop")
    root = git_repo.root
    assert "1 passed" in _run(root, "pytest", "-q", "-p", "no:cacheprovider", "--impacta")

    # What it runs on import is another thing now.
    (root / other).write_text("import missing, os\n\n\ndef test_other():\n    assert missing\n")
    assert "test_other.py" not in _run(root, "impacta", "select").split("Not traced")[0]
    assert "error" not in _run(root, "pytest", "-q", "-p", "no:cacheprovider", "--impacta")
