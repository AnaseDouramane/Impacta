"""How a replayed selection is counted."""

from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any

import pytest

from impacta.store import CoverageMap
from impacta_bench import replay


def test_a_test_named_twice_counts_once(monkeypatch: pytest.MonkeyPatch) -> None:
    known = ["t.py::test_a[1]", "t.py::test_a[2]", "t.py::test_b", "t.py::test_c"]
    opened = nullcontext(SimpleNamespace(test_ids=lambda: known))
    monkeypatch.setattr(CoverageMap, "open", lambda config: opened)
    monkeypatch.setattr(replay, "bench_config", lambda env: None)
    chosen = ["t.py::test_a", "t.py::test_a[1]", "t.py::test_b", "t.py::test_new"]
    selection = SimpleNamespace(needs_full_suite=False, nodeids=chosen)
    before: dict[str, Any] = {"selected": [], "selected_tests": 0, "total_tests": 4}
    env: Any = None
    assert replay._count(selection, before, env) == 4  # both cases of a, b, and the new one
