"""Record which project lines run under each context, through ``sys.monitoring``.

Python 3.12 and later report each line the first time it runs, then leave it
alone until asked again: a test pays for the lines it runs, not for how often.
coverage.py measures this way too, but for one context. To see a line again in
the next test, every event in the process has to be turned back on, those of the
libraries included, which are looked at and refused again in each test: nine
calls out of ten on a real suite. Here only the project's functions that ran
under a context are turned back on when it ends.

What ran is kept in memory and written once, at the end. Many tests run the same
lines of a function, so each set of lines is worked out once.

A forked child (``multiprocessing``, ``os.fork``) may be stopped at any moment, as a
pool stops its workers, or become another program: it puts each line down as it runs
it, in a file mapped in memory, which stays whatever becomes of the process. So does a
Python program a test starts, when something else measures it too.
"""

from __future__ import annotations

import json
import mmap
import os
import sys
import threading
from array import array
from base64 import b64decode, b64encode
from collections.abc import Callable, Iterable, Iterator
from itertools import count
from pathlib import Path
from types import CodeType, FrameType
from typing import Any

# Kept here: a test may take it away for a while, to see its project do without.
_getframe = sys._getframe

REPORT = "lines.json"
FORKED = f"forked-{REPORT}"
# coverage.py's own (1) is left free: the tests may be those of a coverage tool.
_TOOLS = (3, 4, 2, 5)

# A measured file, from the name a code object gives and the frame that starts
# to run it; None for any other.
Judge = Callable[[str, FrameType], "str | None"]


def available() -> bool:
    """Whether this Python can record, beside coverage.py or anything else that measures."""
    monitoring: Any = getattr(sys, "monitoring", None)
    return monitoring is not None and len(_free_tools(monitoring)) >= 2


def _free_tools(monitoring: Any) -> list[int]:
    return [tool for tool in _TOOLS if monitoring.get_tool(tool) is None]


def recorder_of(measuring: Any) -> Recorder | None:
    """A recorder, started, of the files a ``coverage.Coverage`` would measure.

    Its rules on sources, packages and installed libraries are the same either way:
    it is only started, for it to work them out, and stopped. None when it cannot be
    asked, or when this Python cannot record.
    """
    judge = getattr(measuring, "_should_trace", None)
    if judge is None or not available():
        return None
    measuring.start()
    measuring.stop()

    def measured(filename: str, frame: FrameType) -> str | None:
        found = judge(filename, frame)
        return str(found.source_filename) if found.trace else None

    recorder = Recorder(measured)
    return recorder if recorder.start() else None


class Recorder:
    """The lines of the project's code that run, by context."""

    def __init__(self, judge: Judge) -> None:
        self._judge = judge
        self._files: dict[str, str | None] = {}  # as code objects name them -> measured
        self._codes: dict[int, tuple[CodeType, str]] = {}  # held, so that ids stay theirs
        self._ran: list[tuple[CodeType, int]] = []  # since the last switch
        self._context = ""
        # (code, its lines in the order they ran) -> file, lines as bits
        self._sets: dict[tuple[int, tuple[int, ...]], tuple[str, int]] = {}
        self._found: dict[str, dict[str, int]] = {}  # context -> file -> lines as bits
        self._tools: tuple[int, int] | None = None
        self._events = 0
        self._switching = threading.Lock()
        self._held = 0  # of what ran, how much was there before the last fork
        self._kept: _ForkedLines | None = None  # in a forked child

    def start(self) -> bool:
        """Start recording; False when every tool number is taken."""
        monitoring: Any = sys.monitoring  # type: ignore[attr-defined,unused-ignore]
        free = _free_tools(monitoring)
        if len(free) < 2:
            return False
        # Two of them: one sees each code object start once, to find the project's;
        # the other watches those, and is what a switch turns back on.
        finder, watcher = self._tools = (free[0], free[1])
        monitoring.use_tool_id(finder, "impacta-finder")
        monitoring.use_tool_id(watcher, "impacta")
        events, disable = monitoring.events, monitoring.DISABLE
        # Starts as well as lines: Python 3.13 and later only tell the line of a
        # function of one line (a lambda) right after a start, or a resume, they tell.
        self._events = watched = events.PY_START | events.PY_RESUME | events.LINE
        follow, note = self._follow, self._ran.append

        def on_found(code: CodeType, offset: int) -> object:
            if follow(code, _getframe(1)):
                monitoring.set_local_events(watcher, code, watched)
            return disable

        def on_start(code: CodeType, offset: int) -> object:
            return disable

        def on_line(code: CodeType, line: int) -> object:
            note((code, line))
            return disable

        monitoring.register_callback(finder, events.PY_START, on_found)
        monitoring.register_callback(watcher, events.PY_START, on_start)
        monitoring.register_callback(watcher, events.PY_RESUME, on_start)
        monitoring.register_callback(watcher, events.LINE, on_line)
        monitoring.set_events(finder, events.PY_START)
        return True

    def _follow(self, code: CodeType, frame: FrameType) -> bool:
        name = code.co_filename
        # Code made from a string ("<string>", a dataclass's __init__) is in no file:
        # its line numbers would be taken for those of the module that made it.
        if name.startswith("<"):
            return False
        try:
            file = self._files[name]
        except KeyError:
            file = self._files[name] = self._judge(name, frame)
        # Annotations have code of their own (Python 3.14), run only when asked for.
        if file is None or code.co_name == "__annotate__":
            return False
        self._codes[id(code)] = (code, file)
        return True

    def switch(self, context: str) -> None:
        """Record what runs from now on under ``context``."""
        with self._switching:
            self._close()
            self._context = context

    def _close(self) -> None:
        """Give what ran since the last switch to its context, and watch that code again."""
        # Another thread may add to the list meanwhile: what it adds is the next one's.
        count = len(self._ran)
        if not count:
            return
        ran = self._ran[:count]
        del self._ran[:count]
        by_code: dict[int, list[int]] = {}
        for code, line in ran:
            key = id(code)
            if key in by_code:
                by_code[key].append(line)
            else:
                by_code[key] = [line]
        found = self._found.setdefault(self._context, {})
        monitoring: Any = sys.monitoring  # type: ignore[attr-defined,unused-ignore]
        watch, events = monitoring.set_local_events, self._events
        watcher = self._tools[1] if self._tools is not None else None
        sets, codes = self._sets, self._codes
        for key, lines in by_code.items():
            code, file = codes[key]
            if watcher is not None:
                watch(watcher, code, 0)
                watch(watcher, code, events)
            which = (key, tuple(lines))
            known = sets.get(which)
            if known is None:
                bits = 0
                for line in lines:
                    bits |= 1 << line
                known = sets[which] = (file, bits)
            found[file] = found.get(file, 0) | known[1]

    def stop(self) -> None:
        """Stop for good, and give what ran last to its context."""
        with self._switching:
            self._release()
            self._close()

    def abandon(self) -> None:
        """Stop in a forked child: what it runs is not recorded."""
        self._switching = threading.Lock()  # another thread of the parent may have held it
        self._release()
        self._ran.clear()
        self._found.clear()

    def forking(self) -> None:
        """Say that this process is about to fork."""
        self._held = len(self._ran)

    def forked(self, fork: str) -> None:
        """Say that this process, itself a fork, made one."""
        if self._kept is not None:
            self._kept.add([fork])

    def follow_fork(self, folder: Path, fork: str) -> None:
        """In a child process: put each line down as it runs, under the current context.

        A line that ran since the last switch, before the fork, is not seen again:
        it is the parent's, under the same context. Raises ``OSError`` when there is
        no room for the lines.
        """
        if self._tools is None:
            raise OSError("not recording")
        self._switching = threading.Lock()  # another thread of the parent may have held it
        ran = self._ran[self._held :]
        self._ran.clear()
        self._found.clear()
        files = dict.fromkeys(file for file in self._files.values() if file is not None)
        kept = self._kept = _ForkedLines(folder / f"{FORKED}.{fork}", self._context, files)
        monitoring: Any = sys.monitoring  # type: ignore[attr-defined,unused-ignore]
        disable, codes = monitoring.DISABLE, self._codes
        numbers: dict[int, int] = {}  # of the file each code object is in

        def on_line(code: CodeType, line: int) -> object:
            key = id(code)
            number = numbers.get(key)
            if number is None:
                number = numbers[key] = kept.number(codes[key][1])
            kept.keep(number + line)
            return disable

        for code, line in ran:
            on_line(code, line)
        monitoring.register_callback(self._tools[1], monitoring.events.LINE, on_line)

    def _release(self) -> None:
        if self._tools is None:
            return
        monitoring: Any = sys.monitoring  # type: ignore[attr-defined,unused-ignore]
        (finder, watcher), self._tools = self._tools, None
        monitoring.set_events(finder, 0)
        for code, _ in list(self._codes.values()):
            monitoring.set_local_events(watcher, code, 0)
        events = monitoring.events
        for tool in (finder, watcher):
            for event in (events.PY_START, events.PY_RESUME, events.LINE):
                monitoring.register_callback(tool, event, None)
            monitoring.free_tool_id(tool)

    def write(self, folder: Path) -> None:
        """Leave what was recorded in a run's folder, for ``read``."""
        files: dict[str, int] = {}
        masks: dict[int, int] = {}
        contexts = {
            context: [
                number
                for file, bits in found.items()
                for number in (
                    files.setdefault(file, len(files)),
                    masks.setdefault(bits, len(masks)),
                )
            ]
            for context, found in self._found.items()
        }
        payload = {
            "files": list(files),
            "lines": [b64encode(numbits(bits)).decode("ascii") for bits in masks],
            "contexts": contexts,
        }
        # A process that ends while writing leaves no half file behind.
        target = folder / f"{REPORT}.{os.getpid()}"
        partial = folder / f"partial-{target.name}"
        partial.write_text(json.dumps(payload), encoding="utf-8")
        partial.replace(target)


# In what a forked child ran, a line is a number: its file's, then its own.
_LINE_BITS = 20
_ROOM = 1 << 12  # lines in the first mapped file; each one after has twice as many
_MOST_FILES = 9  # mapped files for one child: two million lines


class _ForkedLines:
    """The lines a forked child runs, on disk from the moment they run.

    ``path`` is a report: the context and the names of the files, then what comes up
    later, one to a line: another file, a fork of this child in a list, or null when
    some lines could not be kept. The lines are in ``path.0``, ``path.1``...
    """

    def __init__(self, path: Path, context: str, files: Iterable[str]) -> None:
        self._path = path
        self._numbers = {file: number for number, file in enumerate(files)}
        self._making = threading.RLock()  # a signal may come while it is held
        self._made = 0
        self._room = self._more_room()
        # Last: a child whose report is there is one whose lines are kept.
        with path.open("x", encoding="utf-8") as report:
            report.write(json.dumps({"context": context, "files": list(self._numbers)}) + "\n")

    def number(self, file: str) -> int:
        """The number of a file, times the lines one can have."""
        with self._making:
            number = self._numbers.get(file)
            if number is None:
                number = self._numbers[file] = len(self._numbers)
                self.add(file)
        return number << _LINE_BITS

    def keep(self, cell: int) -> None:
        while True:
            room = self._room
            cells, free = room
            place = next(free)
            if place < len(cells):
                try:
                    cells[place] = cell
                except ValueError:  # no room for such a number
                    self.add(None)
                return
            with self._making:
                if self._room is room:
                    try:
                        self._room = self._more_room()
                    except OSError:
                        self.add(None)
                        self._room = (cells, count())  # over what it held: some is lost anyway

    def add(self, item: str | list[str] | None) -> None:
        try:
            with self._path.open("a", encoding="utf-8") as report:
                report.write(json.dumps(item) + "\n")
        except OSError:
            self._path.unlink(missing_ok=True)

    def _more_room(self) -> tuple[memoryview, Iterator[int]]:
        if self._made == _MOST_FILES:
            raise OSError("too many lines")
        size = (_ROOM << self._made) * array("I").itemsize
        with Path(f"{self._path}.{self._made}").open("x+b") as file:
            # Written, not only sized: a full disk says so here, and does not stop
            # the process when a line is put down.
            file.write(bytes(size))
            file.flush()
            mapped = mmap.mmap(file.fileno(), size)
        self._made += 1
        return memoryview(mapped).cast("I"), count()


def fork_measured(folder: Path, fork: str) -> bool:
    """Whether all that a forked child ran was kept, and what its own forks ran."""
    try:
        _, later = _read_fork(folder / f"{FORKED}.{fork}")
    except (OSError, ValueError):
        return False
    forks = [item[0] for item in later if isinstance(item, list)]
    return None not in later and all(fork_measured(folder, inner) for inner in forks)


def _read_fork(report: Path) -> tuple[dict[str, Any], list[Any]]:
    # Without the end of a line still being written.
    head, *later = report.read_text(encoding="utf-8").split("\n")[:-1] or [""]
    return json.loads(head), [json.loads(line) for line in later]


def _forked(folder: Path) -> Iterator[tuple[str, str, bytes]]:
    """What the forked children of a run ran: context, measured file, lines."""
    for report in sorted(folder.glob(f"{FORKED}.*")):
        if report.suffix[1:].isdigit():
            continue  # the lines of one
        try:
            head, later = _read_fork(report)
        except (OSError, ValueError):
            continue
        ran: dict[int, int] = {}
        for part in folder.glob(f"{report.name}.*"):
            cells = array("I")
            cells.frombytes(part.read_bytes())
            for cell in set(cells) - {0}:
                number = cell >> _LINE_BITS
                ran[number] = ran.get(number, 0) | 1 << (cell & (1 << _LINE_BITS) - 1)
        files = [*head["files"], *(item for item in later if isinstance(item, str))]
        for number, bits in sorted(ran.items()):
            if number < len(files):
                yield head["context"], files[number], numbits(bits)


def numbits(bits: int) -> bytes:
    """Lines as coverage.py packs them, and the map keeps them: a bit for each."""
    return bits.to_bytes((bits.bit_length() + 7) // 8, "little")


def union(one: bytes, other: bytes) -> bytes:
    """The lines of either, both packed."""
    if one == other or not other:
        return one
    if not one:
        return other
    bits = int.from_bytes(one, "little") | int.from_bytes(other, "little")
    return bits.to_bytes(max(len(one), len(other)), "little")


def read(folder: Path) -> Iterator[tuple[str, str, bytes]]:
    """What the processes of a run recorded: context, measured file, lines."""
    for part in sorted(folder.glob(f"{REPORT}.*")):
        try:
            raw = json.loads(part.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        files = raw["files"]
        lines = [b64decode(packed) for packed in raw["lines"]]
        for context, numbers in raw["contexts"].items():
            for file, bits in zip(numbers[::2], numbers[1::2], strict=True):
                yield context, files[file], lines[bits]
    yield from _forked(folder)


def recorded(folder: Path) -> bool:
    """Whether a process of a run left what it recorded."""
    return next(folder.glob(f"{REPORT}.*"), None) is not None
