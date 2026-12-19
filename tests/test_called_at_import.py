"""A function body that module-level code runs at import time."""

import os
import subprocess
import sys
from pathlib import Path

from helpers import GitRepo


def _run(root: Path, *command: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("IMPACTA_", "PYTEST_XDIST"))}
    out = subprocess.run(
        [sys.executable, "-m", *command], cwd=root, capture_output=True, text=True, env=env
    )
    return " ".join((out.stdout + out.stderr).split())


def test_a_body_run_at_import_reaches_what_module_level_code_built(git_repo: GitRepo) -> None:
    # humanize builds its ordinal suffixes at import with a marker function
    # defined in another module: no test runs the marker, but every ordinal reads it.
    git_repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    git_repo.write(
        "pyproject.toml",
        "[project]\nname = 'words'\nversion = '0'\n\n"
        "[tool.pytest.ini_options]\ntestpaths = ['tests']\npythonpath = ['src']\n",
    )
    git_repo.write("src/words/__init__.py", "")
    git_repo.write("src/words/marks.py", "def mark(text):\n    return text\n")
    git_repo.write(
        "src/words/number.py",
        "from words.marks import mark\n\nSUFFIXES = [mark('th'), mark('st')]\n\n\n"
        "def ordinal(n):\n    return f'{n}{SUFFIXES[n % 2]}'\n\n\n"
        "def double(n):\n    return n * 2\n",
    )
    git_repo.write(
        "tests/test_number.py",
        "from words.number import double, ordinal\n\n\n"
        "def test_ordinal():\n    assert ordinal(1) == '1st'\n\n\n"
        "def test_double():\n    assert double(2) == 4\n",
    )
    git_repo.commit("words")
    root = git_repo.root
    assert "2 passed" in _run(root, "pytest", "-q", "-p", "no:cacheprovider", "--impacta")

    marks = root / "src/words/marks.py"
    marks.write_text(marks.read_text().replace("return text", "return text.upper()"))
    found = _run(root, "impacta", "select")
    assert "tests/test_number.py::test_ordinal" in found
    assert "test_double" not in found


def test_a_module_getattr_run_at_import_runs_every_importer(git_repo: GitRepo) -> None:
    # Jinja's __getattr__ answers deprecated names: it answers every missing
    # attribute, whatever its name, so no name can be followed.
    git_repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    git_repo.write(
        "pyproject.toml",
        "[project]\nname = 'words'\nversion = '0'\n\n"
        "[tool.pytest.ini_options]\ntestpaths = ['tests']\npythonpath = ['src']\n",
    )
    git_repo.write(
        "src/words/__init__.py",
        "def __getattr__(name):\n    if name == 'VERSION':\n        return '1'\n"
        "    raise AttributeError(name)\n\n\nLEGACY = hasattr(__import__('words'), 'OLD')\n",
    )
    git_repo.write(
        "tests/test_words.py", "import words\n\n\ndef test_legacy():\n    assert not words.LEGACY\n"
    )
    git_repo.commit("words")
    root = git_repo.root
    assert "1 passed" in _run(root, "pytest", "-q", "-p", "no:cacheprovider", "--impacta")

    init = root / "src/words/__init__.py"
    init.write_text(init.read_text().replace("name == 'VERSION'", "name != 'VERSION'"))
    found = _run(root, "impacta", "select")
    assert "tests/test_words.py" in found
    assert "__getattr__ changed" in found


def test_a_changed_constant_reaches_the_tests_that_ran_its_reading_line(git_repo: GitRepo) -> None:
    # FastAPI's __version__ is read by its telemetry, in one branch of a function
    # every request runs: only the tests that took that branch can see a new value.
    git_repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    git_repo.write(
        "pyproject.toml",
        "[project]\nname = 'app'\nversion = '0'\n\n"
        "[tool.pytest.ini_options]\ntestpaths = ['tests']\npythonpath = ['src']\n",
    )
    git_repo.write("src/app/__init__.py", "VERSION = '1.0'\n")
    git_repo.write(
        "src/app/serve.py",
        "import app\n\n\ndef handle(request, traced=False):\n    answer = request.upper()\n"
        "    if traced:\n        answer += app.VERSION\n    return answer\n",
    )
    git_repo.write(
        "tests/test_serve.py",
        "from app.serve import handle\n\n\n"
        "def test_plain():\n    assert handle('a') == 'A'\n\n\n"
        "def test_traced():\n    assert handle('a', traced=True).startswith('A')\n",
    )
    git_repo.commit("app")
    root = git_repo.root
    assert "2 passed" in _run(root, "pytest", "-q", "-p", "no:cacheprovider", "--impacta")

    init = root / "src/app/__init__.py"
    init.write_text("VERSION = '1.1'\n")
    found = _run(root, "impacta", "select")
    assert "tests/test_serve.py::test_traced" in found
    assert "test_plain" not in found


def test_a_changed_docstring_runs_its_doctests(git_repo: GitRepo) -> None:
    # humanize collects doctests from its modules: an edited example must run.
    git_repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    git_repo.write(
        "pyproject.toml",
        "[project]\nname = 'words'\nversion = '0'\n\n[tool.impacta]\nsource-paths = ['src']\n"
        "test-paths = ['src', 'tests']\n\n"
        "[tool.pytest.ini_options]\ntestpaths = ['src', 'tests']\npythonpath = ['src']\n"
        "addopts = '--doctest-modules'\n",
    )
    git_repo.write("src/words/__init__.py", "")
    git_repo.write(
        "src/words/shout.py",
        'def shout(text):\n    """Shout.\n\n    >>> shout("hi")\n    \'HI\'\n    """\n'
        "    return text.upper()\n\n\ndef whisper(text):\n    return text.lower()\n",
    )
    git_repo.write(
        "tests/test_words.py",
        "from words.shout import whisper\n\n\n"
        "def test_whisper():\n    assert whisper('A') == 'a'\n",
    )
    git_repo.commit("words")
    root = git_repo.root
    assert "2 passed" in _run(root, "pytest", "-q", "-p", "no:cacheprovider", "--impacta")

    module = root / "src/words/shout.py"
    module.write_text(module.read_text().replace("'HI'", "'HI!'"))
    found = _run(root, "impacta", "select")
    assert "src/words/shout.py::words.shout.shout" in found
    assert "test_whisper" not in found
