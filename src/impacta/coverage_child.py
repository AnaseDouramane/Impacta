"""A coverage.py plugin for the child processes Impacta measures.

It registers nothing: loading it is the point. It notes the project files the
child touches (``impacta.touches``) for the test that started it, and keeps a SIGTERM that
arrives while the process is saving its data at exit from interrupting that
save. A multiprocessing pool stops its workers with terminate() just as
they exit; the signal then started a second save over the first and left an
empty data file, losing the lines the worker ran for a test. Now the signal
waits for the save to finish, then ends the process as it would have.
"""

from __future__ import annotations

import contextlib
import os
import signal
from pathlib import Path
from typing import Any

import coverage.control

from impacta import touches
from impacta.installed import SourceFinder, read_reports

# As in impacta.coverage_plugin, which needs pytest.
_CONTEXT = "IMPACTA_CONTEXT"
_PATCHED = "_impacta_safe_exit"


def _watch_files(options: Any) -> None:
    context = os.environ.get(_CONTEXT)
    if not context or "root" not in options:
        return
    folder = Path(options["folder"])
    touches.child_variables = tuple(options["variables"])
    touches.use_copies(SourceFinder(read_reports(folder)[0]))
    touches.watch(options["root"], tuple(options["skip"]), folder, owner=False)
    touches.enter(context)


def coverage_init(reg: Any, options: Any) -> None:
    with contextlib.suppress(Exception):  # a child must run as it would unmeasured
        _watch_files(options)
    cls = coverage.control.Coverage
    if getattr(cls, _PATCHED, False):
        return
    original_atexit = cls._atexit
    original_on_sigterm = cls._on_sigterm

    def _atexit(self: Any, event: str = "atexit") -> None:
        if getattr(self, "_impacta_saved", False):
            return
        self._impacta_saving = True
        try:
            original_atexit(self, event)
            self._impacta_saved = True
        finally:
            self._impacta_saving = False
        if getattr(self, "_impacta_terminate", False):
            # The SIGTERM that came during the save: end the process now.
            signal.signal(signal.SIGTERM, self._old_sigterm)
            os.kill(os.getpid(), signal.SIGTERM)

    def _on_sigterm(self: Any, signum: int, frame: Any) -> None:
        if getattr(self, "_impacta_saving", False):
            self._impacta_terminate = True  # let the save finish first
            return
        original_on_sigterm(self, signum, frame)

    cls._atexit = _atexit  # type: ignore[method-assign]
    cls._on_sigterm = _on_sigterm  # type: ignore[method-assign, assignment]
    setattr(cls, _PATCHED, True)
