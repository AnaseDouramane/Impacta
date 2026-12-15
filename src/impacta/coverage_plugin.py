"""Pytest plugin that records which lines each test executes.

Impacta loads it with ``-p impacta.coverage_plugin`` and passes its settings
through environment variables. Lines run while a test executes are recorded
under a coverage *context* named after the test's node id. Lines run outside
any test, such as module-level code executed at import time, are recorded
under the empty context.

A fixture with a wider scope than the function runs once, inside whichever
test needs it first. Its setup is recorded under a context of its own, and
each test lists the wider fixtures it uses, so that every one of them gets
those lines, not only the first.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import coverage
import pytest

ENV_DATA_FILE = "IMPACTA_COVERAGE_DATA"
ENV_SOURCES = "IMPACTA_COVERAGE_SOURCES"
ENV_REPORT = "IMPACTA_REPORT"
# Coverage context of a wider fixture's setup. Node ids never start with "@".
FIXTURE_CONTEXT = "@fixture:"

_coverage: coverage.Coverage | None = None
_results: dict[str, dict[str, object]] = {}
_current = ""  # the context of the test being run


def _start() -> None:
    global _coverage
    data_file = os.environ.get(ENV_DATA_FILE)
    if _coverage is not None or not data_file:
        return
    sources = [path for path in os.environ.get(ENV_SOURCES, "").split(os.pathsep) if path]
    _coverage = coverage.Coverage(
        data_file=data_file,
        # One data file per process, so pytest-xdist workers do not overwrite
        # each other. Impacta combines them after the run.
        data_suffix=True,
        source=sources or None,
        config_file=False,
        branch=False,
    )
    # The sys.monitoring core (the default on Python 3.14) records each line
    # only the first time it runs, so later tests would not see it. Per-test
    # contexts need every execution, which the C tracer records.
    _coverage.set_option("run:core", "ctrace")
    _coverage.start()


@pytest.hookimpl(tryfirst=True)
def pytest_load_initial_conftests(early_config: pytest.Config) -> None:
    # Start before conftest files are imported, so their imports are measured too.
    _start()


def pytest_configure(config: pytest.Config) -> None:
    _start()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item: pytest.Item, nextitem: pytest.Item | None) -> object:
    global _current
    result = _results.setdefault(item.nodeid, {"outcome": "passed", "duration": 0.0})
    result["fixtures"] = _wider_fixtures(item)
    _current = item.nodeid
    if _coverage is not None:
        _coverage.switch_context(item.nodeid)
    try:
        return (yield)
    finally:
        _current = ""
        if _coverage is not None:
            _coverage.switch_context("")


@pytest.hookimpl(wrapper=True)
def pytest_fixture_setup(fixturedef: pytest.FixtureDef[object], request: object) -> object:
    if _coverage is None or fixturedef.scope == "function":
        return (yield)
    _coverage.switch_context(f"{FIXTURE_CONTEXT}{fixturedef.argname}")
    try:
        return (yield)
    finally:
        _coverage.switch_context(_current)


def _wider_fixtures(item: pytest.Item) -> list[str]:
    """Fixtures the test uses whose scope is wider than the function."""
    info = getattr(item, "_fixtureinfo", None)
    definitions = getattr(info, "name2fixturedefs", None)
    if not isinstance(definitions, dict):
        return sorted(getattr(item, "fixturenames", ()))  # every fixture: more, never less
    return sorted(
        name
        for name, defs in definitions.items()
        if defs and getattr(defs[-1], "scope", "function") != "function"
    )


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    result = _results.setdefault(report.nodeid, {"outcome": "passed", "duration": 0.0})
    result["duration"] = float(str(result["duration"])) + report.duration
    if report.failed:
        result["outcome"] = "failed"
        if "message" not in result:
            from impacta.failures import compact_failure

            result["message"] = compact_failure(report.longreprtext)
    elif report.skipped and result["outcome"] == "passed":
        result["outcome"] = "skipped"


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config: pytest.Config) -> None:
    global _coverage
    report_path = os.environ.get(ENV_REPORT)
    if report_path and _results:
        # With pytest-xdist, the controller and every worker write their own file.
        target = Path(f"{report_path}.{os.getpid()}")
        target.write_text(json.dumps(_results, sort_keys=True), encoding="utf-8")
    if _coverage is None:
        return
    _coverage.stop()
    _coverage.save()
    _coverage = None
