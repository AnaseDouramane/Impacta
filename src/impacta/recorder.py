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
"""

from __future__ import annotations

import json
import os
import sys
import threading
from base64 import b64decode, b64encode
from collections.abc import Callable, Iterator
from pathlib import Path
from types import CodeType, FrameType
from typing import Any

REPORT = "lines.json"
# coverage.py's own (1) is left free: the tests may be those of a coverage tool.
_TOOLS = (3, 4, 2, 5)

# A measured file, from the name a code object gives and the frame that starts
# to run it; None for any other.
Judge = Callable[[str, FrameType], "str | None"]


def available() -> bool:
    return hasattr(sys, "monitoring")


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

    def start(self) -> bool:
        """Start recording; False when every tool number is taken."""
        monitoring: Any = sys.monitoring  # type: ignore[attr-defined,unused-ignore]
        free = [tool for tool in _TOOLS if monitoring.get_tool(tool) is None]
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
            if follow(code, sys._getframe(1)):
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


def recorded(folder: Path) -> bool:
    """Whether a process of a run left what it recorded."""
    return next(folder.glob(f"{REPORT}.*"), None) is not None
