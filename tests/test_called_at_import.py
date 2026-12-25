"""A function body that module-level code runs at import time."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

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


CODEC = (
    "class {name}:\n"
    "    def __init__(self, name, size):\n"
    "        self.name = name\n"
    "        self.keep(size)\n\n"
    "    def keep(self, size):\n"
    "        self.size = size\n"
    "        self.kept = True\n\n\n"
)


@pytest.mark.parametrize("line", ["self.name = name", "self.size = size"], ids=["init", "method"])
@pytest.mark.parametrize("place", ["library", "test file", "subclass"])
def test_an_object_made_at_import_carries_its_methods(
    git_repo: GitRepo, place: str, line: str
) -> None:
    # yamllint lists its codecs at the top of a test file, and no test makes one: what
    # changed runs before any test, and only the class is named where it is called.
    made = "CODECS = [{0}('utf-8', 1), {0}('utf-16', 2)]\n\n\n"
    uses = (
        "def test_codecs():\n    assert [c.name for c in CODECS if c.size]\n\n\n"
        "def test_other():\n    assert 1\n"
    )
    library, tests = CODEC.format(name="Codec") + made.format("Codec"), ""
    if place == "test file":
        library, tests = "", library
    elif place == "subclass":
        library = CODEC.format(name="Codec") + "class Wide(Codec):\n    pass\n\n\n"
        library += made.format("Wide")
    git_repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    git_repo.write("pyproject.toml", "[tool.pytest.ini_options]\npythonpath = ['src']\n")
    git_repo.write("src/codecs_of.py", library or "CODECS = []\n")
    head = tests or "from codecs_of import CODECS\n\n\n"
    git_repo.write("tests/test_codecs.py", head + uses)
    git_repo.commit("codecs")
    root = git_repo.root
    assert "2 passed" in _run(root, "pytest", "-q", "-p", "no:cacheprovider", "--impacta")

    changed = root / ("tests/test_codecs.py" if place == "test file" else "src/codecs_of.py")
    changed.write_text(changed.read_text().replace(line, line.split(" = ")[0] + " = None"))
    found = _run(root, "impacta", "select")
    assert "tests/test_codecs.py::test_codecs" in found
    assert "test_other" not in found


def test_an_overload_is_not_taken_for_a_method_run_at_import(git_repo: GitRepo) -> None:
    # marshmallow swapped "None | T" for "T | None" in an overload of Field: the line
    # holds the "..." too, and it had run, as every "def" does.
    git_repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    git_repo.write("pyproject.toml", "[tool.pytest.ini_options]\npythonpath = ['src']\n")
    git_repo.write(
        "src/fields.py",
        "import typing\n\n\nclass Field:\n"
        "    @typing.overload\n    def load(self, value: None) -> None: ...\n"
        "    @typing.overload\n    def load(\n        self, value: int\n    ) -> int | None: ...\n"
        "    def load(self, value):\n        return value\n\n\nFIELD = Field()\n",
    )
    git_repo.write(
        "tests/test_fields.py",
        "from fields import FIELD\n\n\ndef test_field():\n    assert FIELD\n\n\n"
        "def test_type():\n    assert type(FIELD)\n",
    )
    git_repo.commit("fields")
    root = git_repo.root
    assert "2 passed" in _run(root, "pytest", "-q", "-p", "no:cacheprovider", "--impacta")

    fields = root / "src/fields.py"
    fields.write_text(fields.read_text().replace("int | None", "None | int"))
    # One of the two, to see that the file still loads.
    assert "1 test(s) to run" in _run(root, "impacta", "select")


def test_a_default_used_at_import_reaches_what_it_made(git_repo: GitRepo) -> None:
    git_repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    git_repo.write("pyproject.toml", "[tool.pytest.ini_options]\npythonpath = ['src']\n")
    git_repo.write(
        "src/boxes.py",
        "def box(name, size=1):\n    return name * size\n\n\nBOX = box('a')\n\n\n"
        "def free():\n    return 2\n",
    )
    git_repo.write(
        "tests/test_boxes.py",
        "from boxes import BOX, box, free\n\n\n"
        "def test_made():\n    assert BOX == 'a'\n\n\n"
        "def test_makes():\n    assert box('a', 2) == 'aa'\n\n\n"
        "def test_other():\n    assert free()\n",
    )
    git_repo.commit("boxes")
    root = git_repo.root
    assert "3 passed" in _run(root, "pytest", "-q", "-p", "no:cacheprovider", "--impacta")

    boxes = root / "src/boxes.py"
    boxes.write_text(boxes.read_text().replace("size=1", "size=3"))
    found = _run(root, "impacta", "select")
    assert "tests/test_boxes.py::test_made" in found
    assert "test_other" not in found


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
