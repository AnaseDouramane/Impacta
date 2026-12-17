"""A coverage.py plugin for the child processes Impacta measures.

It registers nothing: loading it is the point. It makes the save at exit
safe from a SIGTERM arriving in the middle of it. A multiprocessing pool
stops its workers with terminate() as they exit; without this, the signal
interrupted the save that exit had started and left an empty data file, and
the lines the worker ran for a test were lost.
"""

from __future__ import annotations

import signal
from typing import Any

import coverage.control

_PATCHED = "_impacta_safe_exit"


def coverage_init(reg: Any, options: Any) -> None:
    cls = coverage.control.Coverage
    if getattr(cls, _PATCHED, False):
        return
    original = cls._atexit

    def _atexit(self: Any, event: str = "atexit") -> None:
        if getattr(self, "_impacta_saved", False):
            return  # saved already: the signal came during or after that save
        blocked = hasattr(signal, "pthread_sigmask")
        if blocked:
            previous = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
        try:
            original(self, event)
            self._impacta_saved = True
        finally:
            if blocked:
                signal.pthread_sigmask(signal.SIG_SETMASK, previous)

    cls._atexit = _atexit  # type: ignore[method-assign]
    setattr(cls, _PATCHED, True)
