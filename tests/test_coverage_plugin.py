import subprocess
import sys

import pytest


def test_selected_tests_that_no_longer_exist_are_named() -> None:
    from impacta.coverage_plugin import missing

    collected = ["tests/test_a.py::test_x", "tests/test_a.py::test_y[1]"]
    wanted = {
        "tests/test_a.py::test_x",
        "tests/test_a.py::test_y",  # runs as test_y[1]
        "tests/test_a.py::test_gone",
        "tests/test_b.py::test_elsewhere",  # its file was not collected: nothing to say
        "tests/test_a.py",
    }
    assert missing(wanted, collected) == ["tests/test_a.py::test_gone"]


def test_deselected_stand_ins_without_a_node_id(monkeypatch: pytest.MonkeyPatch) -> None:
    # testmon reports the tests it skips with stand-in objects that have no node id.
    from impacta import coverage_plugin

    monkeypatch.setattr(coverage_plugin, "_items", set())

    class Item:
        nodeid = "tests/test_a.py::test_one"

    coverage_plugin.pytest_deselected([object(), Item()])  # type: ignore[list-item]
    assert coverage_plugin._items == {"tests/test_a.py::test_one"}


def test_plugin_loads_no_library_before_measuring() -> None:
    """What it imports first is missing from the map of that library's own project."""
    code = (
        "import sys, pytest; before = set(sys.modules); import impacta.coverage_plugin; "
        "new = {name.split('.')[0] for name in set(sys.modules) - before}; "
        "print(*sorted(new & {'rich', 'typer', 'click', 'yaml', 'mcp', 'pydantic'}))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == ""
