"""Pytest plugin: ``pytest --impacta`` runs only the tests affected by your changes.

Installed through the ``pytest11`` entry point, so it is available wherever
Impacta is installed. It does nothing unless ``--impacta`` is passed.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from impacta.engine import EngineSelection

_SELECTION_KEY: pytest.StashKey[EngineSelection] = pytest.StashKey()


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("impacta", "Impacta test selection")
    group.addoption(
        "--impacta",
        action="store_true",
        default=False,
        help="Run only the tests affected by changes since --impacta-base.",
    )
    group.addoption(
        "--impacta-base",
        default="HEAD",
        metavar="REF",
        help="Git ref to compare the working tree against (default: HEAD).",
    )
    group.addoption(
        "--impacta-budget",
        type=float,
        default=None,
        metavar="SECONDS",
        help="Keep only the riskiest affected tests that fit in this many seconds.",
    )


def pytest_collection_modifyitems(
    session: pytest.Session, config: pytest.Config, items: list[pytest.Item]
) -> None:
    if not config.getoption("impacta"):
        return
    from impacta.config import load_config
    from impacta.engine import select

    project = load_config(config.rootpath)
    selection = select(
        project,
        base=config.getoption("impacta_base"),
        budget_seconds=config.getoption("impacta_budget"),
    )
    config.stash[_SELECTION_KEY] = selection
    if selection.needs_full_suite:
        return

    wanted = set(selection.nodeids)
    keep: list[pytest.Item] = []
    drop: list[pytest.Item] = []
    for item in items:
        nodeid = _project_nodeid(item, project.root)
        file = nodeid.split("::", 1)[0]
        function = nodeid.split("[", 1)[0]  # parametrized tests share their function's id
        (keep if wanted & {nodeid, file, function} else drop).append(item)
    if drop:
        config.hook.pytest_deselected(items=drop)
        items[:] = keep


def pytest_report_collectionfinish(config: pytest.Config) -> list[str]:
    selection = config.stash.get(_SELECTION_KEY, None)
    if selection is None:
        return []
    if selection.needs_full_suite:
        lines = ["impacta: running the full suite"]
        lines += [f"  {reason}" for reason in selection.full_suite_reasons]
        return lines
    lines = [
        f"impacta: {len(selection.tests)} selected from {len(selection.changed_files)} "
        f"changed file(s) since {selection.base} ({selection.strategy})"
    ]
    if selection.dropped_by_budget:
        lines.append(f"impacta: {len(selection.dropped_by_budget)} left out by the time budget")
    return lines


def _project_nodeid(item: pytest.Item, root: Path) -> str:
    """The item's node id relative to the project root, whatever pytest's rootdir is."""
    file, _, rest = item.nodeid.partition("::")
    with contextlib.suppress(ValueError):
        file = item.path.resolve().relative_to(root.resolve()).as_posix()
    return f"{file}::{rest}" if rest else file
