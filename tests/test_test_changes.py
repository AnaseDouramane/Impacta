import textwrap

from helpers import GitRepo, edit_line, sample_repo_with_map
from impacta.config import load_config
from impacta.engine import select
from impacta.test_changes import changed_tests

SOURCE = textwrap.dedent(
    """\
    import pytest

    LIMIT = 3


    @pytest.fixture
    def value() -> int:
        return 1


    @pytest.mark.parametrize("n", [1, 2])
    def test_one(n: int) -> None:
        assert n < LIMIT


    class TestGroup:
        def helper(self) -> int:
            return 2

        def test_two(self) -> None:
            assert self.helper() == 2
    """
)


def test_changes_inside_tests() -> None:
    # Lines edited in place: the same numbers before and after.
    assert changed_tests(SOURCE, "t.py", {13}, (SOURCE, {13})) == ["t.py::test_one"]
    assert changed_tests(SOURCE, "t.py", {11, 21}, (SOURCE, {11, 21})) == [
        "t.py::test_one",
        "t.py::TestGroup::test_two",
    ]


def test_without_the_file_before_the_whole_file_runs() -> None:
    # Lines the edit deleted would not show.
    assert changed_tests(SOURCE, "t.py", {13}) is None


def test_a_line_deleted_from_a_helper_method_reaches_its_class() -> None:
    # Only a deletion: no new line at all, and the deleted line sits in a helper method.
    old = SOURCE.replace("            return 2\n", "            two = 2\n            return two\n")
    reached = changed_tests(SOURCE, "t.py", set(), (old, {18}))
    assert reached == ["t.py::TestGroup"]


def test_a_line_deleted_from_a_helper_selects_its_tests() -> None:
    old = (
        "def helper():\n    x = 1\n    x += 1\n    return x\n\n\n"
        "def test_a():\n    assert helper() == 2\n\n\ndef test_b():\n    assert True\n"
    )
    new = old.replace("    x += 1\n", "")
    assert changed_tests(new, "t.py", set(), (old, {3})) == ["t.py::test_a"]


def test_a_deleted_test_is_not_selected() -> None:
    old = "def test_a():\n    pass\n\n\ndef test_b():\n    pass\n"
    new = "def test_a():\n    pass\n"
    assert changed_tests(new, "t.py", set(), (old, {3, 4, 5, 6})) == []


def test_changes_outside_tests_need_the_whole_file() -> None:
    assert changed_tests(SOURCE, "t.py", {3}) is None  # module constant
    assert changed_tests(SOURCE, "t.py", {8}) is None  # fixture
    assert changed_tests(SOURCE, "t.py", {18}) is None  # helper method
    assert changed_tests("def broken(:\n", "t.py", {1}) is None


def test_engine_runs_only_the_edited_test(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    test_file = repo.root / "tests/test_money.py"
    edit_line(test_file, 9, '    assert format_price(1250) == "€12.50"  # a comment')
    assert select(load_config(repo.root)).nodeids == []
    edit_line(test_file, 9, '    assert format_price(1250) == "€12.50", "edited"')
    selection = select(load_config(repo.root))
    assert selection.nodeids == ["tests/test_money.py::test_format_price"]
    # The map saw the test run that line, and the edit sits inside the test.
    assert set(selection.explain("tests/test_money.py::test_format_price")) == {
        "runs tests/test_money.py:9",
        "test changed",
    }


def test_engine_follows_an_import_change_to_the_tests_that_read_it(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    test_file = repo.root / "tests/test_money.py"
    edit_line(test_file, 1, "from shop.money import format_price, to_cents  # noqa")
    assert select(load_config(repo.root)).nodeids == []  # same bindings: nothing to run
    edit_line(test_file, 1, "from shop.money import format_price as to_cents, format_price")
    assert select(load_config(repo.root)).nodeids == ["tests/test_money.py::test_to_cents_rounds"]


def test_engine_runs_whole_file_for_effects_at_import(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    test_file = repo.root / "tests/test_money.py"
    test_file.write_text("import os\nos.environ['X'] = '1'\n" + test_file.read_text())
    assert select(load_config(repo.root)).nodeids == ["tests/test_money.py"]


def test_unittest_classes_are_test_classes() -> None:
    source = (
        "import unittest\n\n\nclass FlattenTests(unittest.TestCase):\n"
        "    def test_basic(self):\n        assert True\n"
    )
    assert changed_tests(source, "tests/t.py", [6], (source, {6})) == [
        "tests/t.py::FlattenTests::test_basic"
    ]


def test_hooks_and_module_setup_reach_every_test() -> None:
    old = "def setup_module():\n    pass\n\n\ndef test_a():\n    pass\n"
    new = old.replace("pass\n\n\ndef test_a", "print('x')\n\n\ndef test_a", 1)
    assert changed_tests(new, "tests/t.py", [2], (old, {2})) is None


def test_an_edit_to_a_helper_method_runs_its_class() -> None:
    new = SOURCE.replace("            return 2\n", "            return 3\n")
    # The class as a whole, with any tests it inherits.
    assert changed_tests(new, "t.py", {18}, (SOURCE, {18})) == ["t.py::TestGroup"]


def test_relative_imports_reach_test_helpers() -> None:
    import ast
    from pathlib import PurePosixPath

    from impacta.import_time import imports_any

    helpers = {PurePosixPath("tests/__init__.py"), PurePosixPath("tests/tools.py")}
    file = PurePosixPath("tests/test_a.py")
    assert imports_any(
        ast.parse("from . import Mixin\n"), {PurePosixPath("tests/__init__.py")}, file
    )
    assert imports_any(ast.parse("from .tools import make\n"), helpers, file)
    assert imports_any(ast.parse("from . import tools\n"), {PurePosixPath("tests/tools.py")}, file)
    deeper = PurePosixPath("tests/unit/test_b.py")
    assert imports_any(ast.parse("from .. import Mixin\n"), helpers, deeper)
    assert not imports_any(ast.parse("from . import Mixin\n"), helpers, deeper)


def test_tests_under_an_if_are_tests() -> None:
    source = (
        "import sys\n\nif sys.platform == 'win32':\n\n    def test_console():\n        assert 1\n"
    )
    assert changed_tests(source, "t.py", {6}, (source, {6})) == ["t.py::test_console"]


def test_a_class_attribute_runs_the_class_with_its_inherited_tests() -> None:
    old = (
        "from base import TestBase\n\n\n"
        "class TestChild(TestBase):\n"
        "    test_inherited = None\n\n"
        "    def test_own(self):\n        assert True\n"
    )
    new = old.replace("    test_inherited = None\n", "")
    assert changed_tests(new, "t.py", set(), (old, {5})) == ["t.py::TestChild"]


def test_turning_autouse_off_runs_the_whole_file() -> None:
    old = (
        "import pytest\n\n\n"
        "@pytest.fixture(autouse=True)\n"
        "def clean():\n    yield\n\n\n"
        "def test_a():\n    assert True\n"
    )
    new = old.replace("autouse=True", "autouse=False")
    assert changed_tests(new, "t.py", {4}, (old, {4})) is None


MIXINS = """import unittest


class Mixin(Protocol):
    def test_shared(self):
        pass


class CacheTest(unittest.TestCase, Mixin):
    pass


class DictTest(unittest.TestCase, Mixin):
    def test_own(self):
        pass


class TestBase:
    def test_base(self):
        pass


class TestChild(TestBase):
    pass
"""


def test_a_mixin_test_is_named_by_the_classes_pytest_runs_it_in() -> None:
    from impacta.test_changes import tests_containing

    assert tests_containing(MIXINS, "t.py", {5}) == [
        "t.py::CacheTest::test_shared",
        "t.py::DictTest::test_shared",
    ]


def test_an_inherited_test_runs_in_the_subclass_too() -> None:
    from impacta.test_changes import tests_containing

    assert tests_containing(MIXINS, "t.py", {19}) == [
        "t.py::TestBase::test_base",
        "t.py::TestChild::test_base",
    ]
