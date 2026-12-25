"""A coverage.py plugin for the child processes Impacta measures.

It registers nothing: loading it is the point. It notes the project files the
child touches (``impacta.touches``) for the test that started it, and keeps a SIGTERM that
arrives while the process is saving its data at exit from interrupting that
save. A multiprocessing pool stops its workers with terminate() just as
they exit; the signal then started a second save over the first and left an
empty data file, losing the lines the worker ran for a test. Now the signal
waits for the save to finish, then ends the process as it would have.

When coverage.py measures the child for someone else (pytest-cov, or the
user's own set-up), nothing of that changes: the plugin is added to their
configuration, and records what Impacta needs by itself.
"""

from __future__ import annotations

import contextlib
import copy
import os
import signal
import time
from collections.abc import Mapping
from itertools import count
from pathlib import Path
from typing import Any

import coverage.control
from coverage.config import CoverageConfig

from impacta import touches
from impacta.installed import SourceFinder, read_reports
from impacta.recorder import Recorder, recorder_of
from impacta.touches import CHILD_PLUGIN

_PATCHED = "_impacta_safe_exit"
_recorder: Recorder | None = None  # beside another measurement


def _watch_files(options: Any) -> None:
    context = os.environ.get(touches.ENV_CONTEXT)
    if not context or "root" not in options:
        return
    folder = Path(options["folder"])
    touches.measuring_children = True
    touches.use_copies(SourceFinder(read_reports(folder)[0]))
    touches.watch(options["root"], tuple(options["skip"]), folder, owner=False)
    touches.enter(context)


_packed = CoverageConfig.serialize


def with_plugin(config: CoverageConfig, settings: Mapping[str, Any]) -> str:
    """A configuration as coverage.py hands it to child processes, with this plugin in it."""
    both = copy.copy(config)
    both.plugins = [*(name for name in config.plugins if name != CHILD_PLUGIN), CHILD_PLUGIN]
    both.plugin_options = {**config.plugin_options, CHILD_PLUGIN: dict(settings)}
    return _packed(both)


def _stay_in_configurations(settings: Mapping[str, Any]) -> None:
    """Have the children of this process recorded too.

    Another measurement may start in it after this one (pytest-cov's hook, up to its
    version 6), and with ``patch = subprocess`` put its own configuration in place
    of the one that came with the process.
    """

    def serialize(self: CoverageConfig) -> str:
        return with_plugin(self, settings)

    CoverageConfig.serialize = serialize  # type: ignore[method-assign]


def _record_lines(options: Any) -> None:
    """Record what this process runs, and its forks, whatever else measures them."""
    global _recorder
    context = os.environ.get(touches.ENV_CONTEXT)
    if not context or _recorder is not None:  # a fork is followed already
        return
    _stay_in_configurations(options)
    folder = Path(options["folder"])
    sources = [str(source) for source in options["sources"]]
    measuring = coverage.Coverage(data_file=None, source=sources or None, config_file=False)
    measuring.set_option("run:core", "ctrace")
    try:
        recorder = recorder_of(measuring)
        if recorder is None:
            raise OSError("cannot record")
        recorder.switch(context)
        recorder.follow_fork(folder, f"{os.getpid()}-{time.time_ns()}")
    except Exception:
        touches.any_code()
        return
    _recorder = recorder
    if not hasattr(os, "register_at_fork"):
        return
    forks = count(1)
    fork = ""

    def before() -> None:
        nonlocal fork
        fork = f"{os.getpid()}-{next(forks)}-{time.time_ns()}"
        recorder.forking()

    def after_in_child() -> None:
        try:
            recorder.follow_fork(folder, fork)
        except OSError:
            recorder.abandon()
            touches.any_code()

    os.register_at_fork(before=before, after_in_child=after_in_child)


def coverage_init(reg: Any, options: Any) -> None:
    with contextlib.suppress(Exception):  # a child must run as it would unmeasured
        _watch_files(options)
    if options.get("record"):
        with contextlib.suppress(Exception):
            _record_lines(options)
        return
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
