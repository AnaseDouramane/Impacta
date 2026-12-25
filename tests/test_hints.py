"""A type named only in annotations carries a change to who reads annotations."""

import pytest

from helpers import GitRepo, build_map
from impacta.config import load_config
from impacta.engine import select
from impacta.hints import handed, reading_lines
from impacta.parsing import parse

ITEM = "class Item(dict):\n    def name(self):\n        return 'item'\n"
SHOP = """\
from pkg.item import Item


class Shop:
    last: Item | None = None

    def find(self, item: Item) -> Item:
        return item

    def close(self):
        return "closed"


def total(items: list[Item]) -> int:
    return len(items)


def make():
    return Item()
"""
TESTS = """\
from pkg.shop import Shop, make, total


def test_find():
    assert Shop().find(1) == 1


def test_close():
    assert Shop().close() == "closed"


def test_total():
    assert total([]) == 0


def test_make():
    assert make() == {}
"""
EVERY = {"test_find", "test_close", "test_total", "test_make"}


@pytest.fixture
def library(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """A library installed elsewhere."""
    site = tmp_path_factory.mktemp("site")
    monkeypatch.setenv("PYTHONPATH", str(site))
    (site / "checks.py").write_text(
        "class Model:\n    pass\n\n\ndef check(thing):\n    return thing\n"
    )


def _selected(repo: GitRepo, files: dict[str, str]) -> set[str]:
    """The tests selected when ``Item`` gets another base."""
    repo.write(".gitignore", ".impacta/\n__pycache__/\n")
    repo.write(
        "pyproject.toml",
        '[project]\nname = "pkg"\nversion = "0"\n'
        '[tool.pytest.ini_options]\npythonpath = ["."]\ntestpaths = ["tests"]\n',
    )
    project = {"pkg/__init__.py": "", "pkg/item.py": ITEM, "pkg/shop.py": SHOP}
    for path, text in {**project, "tests/test_shop.py": TESTS, **files}.items():
        repo.write(path, text)
    repo.commit("project")
    build_map(repo)
    changed = ITEM.replace("class Item(dict)", "class Base(dict):\n    pass\n\n\nclass Item(Base)")
    repo.write("pkg/item.py", changed)
    return {t.path.split("::", 1)[-1] for t in select(load_config(repo.root)).tests}


def test_an_annotation_alone_carries_nothing(git_repo: GitRepo) -> None:
    assert _selected(git_repo, {}) == {"test_make"}


@pytest.mark.usefixtures("library")
@pytest.mark.parametrize(
    "reads",
    [
        # Whoever is given the class may read what its annotations say.
        "import checks\nfrom pkg.shop import Shop\n\nchecks.check(Shop)\n",
        "import checks\nfrom pkg.shop import Shop\n\n\nclass Big(checks.Model, Shop):\n    pass\n",
    ],
)
def test_a_class_a_library_was_given(git_repo: GitRepo, reads: str) -> None:
    selected = _selected(git_repo, {"pkg/more.py": reads})
    assert "tests/test_shop.py" in selected or {"test_find", "test_close"} <= selected


@pytest.mark.usefixtures("library")
def test_a_decorated_function(git_repo: GitRepo) -> None:
    shop = "import checks\n" + SHOP.replace("def total", "@checks.check\ndef total")
    assert _selected(git_repo, {"pkg/shop.py": shop}) == {"test_total", "test_make"}


def test_code_of_the_project_that_reads_annotations(git_repo: GitRepo) -> None:
    reading = (
        "import typing\n\nfrom pkg.shop import total\n\n\n"
        "def kinds():\n    return typing.get_type_hints(total)\n"
    )
    test = (
        "from pkg.kinds import kinds\n\n\ndef test_kinds():\n"
        "    assert set(kinds()) == {'items', 'return'}\n"
    )
    selected = _selected(git_repo, {"pkg/kinds.py": reading, "tests/test_kinds.py": test})
    assert selected == {"test_make", "test_kinds"}


def test_code_that_reads_them_on_import(git_repo: GitRepo) -> None:
    reading = (
        "import typing\n\nfrom pkg.shop import total\n\nKINDS = typing.get_type_hints(total)\n"
    )
    test = "from pkg.kinds import KINDS\n\n\ndef test_kinds():\n    assert len(KINDS) == 2\n"
    selected = _selected(git_repo, {"pkg/kinds.py": reading, "tests/test_kinds.py": test})
    assert selected == EVERY | {"test_kinds"}


def test_a_test_that_reads_annotations(git_repo: GitRepo) -> None:
    test = (
        "import inspect\n\nfrom pkg.shop import total\n\n\n"
        "def test_signature():\n    assert len(inspect.signature(total).parameters) == 1\n\n\n"
        "def test_plain():\n    assert total([]) == 0\n"
    )
    assert _selected(git_repo, {"tests/test_kinds.py": test}) == {"test_make", "test_signature"}


def test_what_a_file_says_of_annotations() -> None:
    tree = parse(
        "import inspect\n\nA = inspect.signature(len)\n\n\n"
        "def f(signature):\n    x = 1\n    return inspect.signature(f)\n"
    )
    assert reading_lines(tree) == {0, 8}
    tree = parse(
        "run(A, key=b.C)\nx.go([D, *E])\nitems.append(F)\nself.do(G)\n\n\n"
        "@deco(H)\nclass K:\n    @other\n    def m(self): ...\n"
    )
    assert handed(tree) == {
        *(("run", "A"), ("run", "C"), (".go", "D"), (".go", "E"), ("do", "G")),
        *(("deco", "H"), ("deco", "K"), ("other", "m")),
    }
