import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from types import FrameType
from typing import Any

import pytest

from impacta.recorder import (
    Recorder,
    available,
    fork_measured,
    numbits,
    read,
    recorded,
    union,
)

needs_monitoring = pytest.mark.skipif(not available(), reason="sys.monitoring is Python 3.12+")

SOURCE = """\
double = lambda n: n * 2


def triple(n):
    return n * 3


def count():
    yield 1
    yield 2
    yield 3


def through_a_string():
    exec("def made():\\n    return 1\\n", globals())
    return made()


def branch(n):
    if n:
        return "yes"
    return "no"
"""


def _lines(bits: bytes) -> set[int]:
    number = int.from_bytes(bits, "little")
    return {line for line in range(number.bit_length()) if number >> line & 1}


class Project:
    """A module of a made-up project, and what a recorder sees of it."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.file = str(folder / "module.py")
        self.names: dict[str, Any] = {"__file__": self.file}
        exec(compile(SOURCE, self.file, "exec"), self.names)
        self.judged: list[str] = []
        self.recorder = Recorder(self._judge)
        assert self.recorder.start()

    def _judge(self, name: str, frame: FrameType) -> str | None:
        assert frame.f_code.co_filename == name
        self.judged.append(name)
        return name if name == self.file else None

    def __getattr__(self, name: str) -> Any:
        return self.names[name]

    def ran(self) -> dict[str, set[int]]:
        """The lines of the module that ran, by context."""
        self.recorder.stop()
        self.recorder.write(self.folder)
        return {name: _lines(bits) for name, file, bits in read(self.folder) if file == self.file}


@pytest.fixture
def project(tmp_path: Path) -> Iterator[Project]:
    made = Project(tmp_path)
    yield made
    made.recorder.stop()


@needs_monitoring
def test_each_context_gets_the_lines_that_ran_under_it(project: Project) -> None:
    project.recorder.switch("one")
    project.branch(True)
    project.recorder.switch("two")
    project.branch(False)
    project.recorder.switch("three")
    project.recorder.switch("four")
    project.branch(True)
    project.branch(False)
    assert project.ran() == {"one": {20, 21}, "two": {20, 22}, "four": {20, 21, 22}}


@needs_monitoring
@pytest.mark.parametrize("times", [1, 50])  # Python specializes what runs often
def test_a_function_of_one_line_is_seen_in_every_context(project: Project, times: int) -> None:
    call: Callable[[int], int]
    for context in ("one", "two", "three"):
        project.recorder.switch(context)
        for call in (project.double, project.triple):
            for _ in range(times):
                call(2)
    assert project.ran() == {"one": {1, 5}, "two": {1, 5}, "three": {1, 5}}


@needs_monitoring
def test_a_generator_goes_on_in_another_context(project: Project) -> None:
    project.recorder.switch("one")
    steps = project.count()
    next(steps)
    project.recorder.switch("two")
    next(steps)
    project.recorder.switch("three")
    next(steps)
    assert project.ran() == {"one": {9}, "two": {10}, "three": {11}}


@needs_monitoring
def test_code_made_from_a_string_has_no_lines_in_the_file(project: Project) -> None:
    project.recorder.switch("one")
    assert project.through_a_string() == 1
    assert project.ran() == {"one": {15, 16}}


@needs_monitoring
def test_a_file_is_judged_once(project: Project) -> None:
    for context in ("one", "two"):
        project.recorder.switch(context)
        project.triple(1)
        project.branch(1)
    assert project.judged.count(project.file) == 1


@needs_monitoring
def test_threads_count_for_the_context_they_run_under(project: Project) -> None:
    for context in ("one", "two"):
        project.recorder.switch(context)
        thread = threading.Thread(target=project.triple, args=(1,))
        thread.start()
        thread.join()
    assert project.ran() == {"one": {5}, "two": {5}}


@needs_monitoring
def test_nothing_is_recorded_or_left_behind_once_stopped(project: Project) -> None:
    monitoring: Any = sys.monitoring  # type: ignore[attr-defined,unused-ignore]
    tools = project.recorder._tools
    assert tools is not None and all(monitoring.get_tool(tool) for tool in tools)
    project.recorder.switch("one")
    project.recorder.stop()
    project.triple(1)
    assert project.ran() == {}
    assert not any(monitoring.get_tool(tool) for tool in tools)


@needs_monitoring
def test_a_forked_child_drops_what_the_parent_recorded(project: Project) -> None:
    project.recorder.switch("one")
    project.triple(1)
    project.recorder.abandon()
    project.triple(1)
    assert project.ran() == {}


def _child(project: Project, fork: str) -> None:
    project.recorder.forking()
    project.recorder.follow_fork(project.folder, fork)


@needs_monitoring
def test_a_forked_child_keeps_what_it_runs(project: Project) -> None:
    project.recorder.switch("one")
    project.triple(1)
    _child(project, "1-1")
    project.triple(1)  # the parent has it, under the same context
    project.branch(1)
    project.double(1)
    found = [(context, _lines(bits)) for context, file, bits in read(project.folder)]
    assert found == [("one", {1, 20, 21})]
    assert fork_measured(project.folder, "1-1")


@needs_monitoring
def test_more_lines_than_one_file_holds(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("impacta.recorder._ROOM", 2)
    _child(project, "1-1")
    list(project.count())
    project.branch(0)
    assert [_lines(bits) for _, _, bits in read(project.folder)] == [{9, 10, 11, 20, 22}]
    assert fork_measured(project.folder, "1-1")
    monkeypatch.setattr("impacta.recorder._MOST_FILES", 3)
    project.triple(1)  # the last place, then one line too many
    project.through_a_string()
    assert not fork_measured(project.folder, "1-1")


@needs_monitoring
def test_the_forks_of_a_fork_count(project: Project) -> None:
    _child(project, "1-1")
    project.recorder.forked("2-1")
    assert not fork_measured(project.folder, "1-1")  # nothing says what that one ran
    _child(project, "2-1")
    assert fork_measured(project.folder, "1-1")


@needs_monitoring
def test_a_fork_with_no_room_for_its_lines(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("impacta.recorder._MOST_FILES", 0)
    with pytest.raises(OSError, match="too many"):
        _child(project, "1-1")
    assert not fork_measured(project.folder, "1-1")


@needs_monitoring
def test_it_does_not_start_without_two_free_tools(tmp_path: Path) -> None:
    monitoring: Any = sys.monitoring  # type: ignore[attr-defined,unused-ignore]
    taken = [tool for tool in (2, 3, 4, 5) if monitoring.get_tool(tool) is None][1:]
    for tool in taken:
        monitoring.use_tool_id(tool, "another")
    try:
        assert not Recorder(lambda name, frame: name).start()
    finally:
        for tool in taken:
            monitoring.free_tool_id(tool)


def test_a_file_cut_short_is_left_out(tmp_path: Path) -> None:
    assert not recorded(tmp_path)
    (tmp_path / "lines.json.1").write_text('{"files": ["a.py"', encoding="utf-8")
    assert recorded(tmp_path)
    assert list(read(tmp_path)) == []


def test_packed_lines() -> None:
    few, many = numbits(1 << 3), numbits(1 << 3 | 1 << 100)
    assert _lines(few) == {3} and _lines(many) == {3, 100}
    assert union(few, many) == union(many, few) == many
    assert union(b"", few) == union(few, b"") == union(few, few) == few
