"""Outlines: what the import-time tracer needs of a file, kept on disk."""

import ast
import hashlib
from pathlib import Path

from impacta.bindings import reads
from impacta.outlines import KEPT_UNUSED, OutlineCache, outline_of

SOURCE = """
import os.path as osp
from . import helpers
from ..pkg import thing as other

import pytest


@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    return osp.join(helpers.ROOT, "x")


@pytest.fixture
def data():
    return other.load()


@pytest.mark.usefixtures("data")
def test_it(setup):
    try:
        import json
    except ImportError:
        pass
    assert setup
"""


def test_an_outline_holds_imports_reads_and_fixtures() -> None:
    tree = ast.parse(SOURCE)
    outline = outline_of(tree)
    assert sorted(outline.imports, key=str) == sorted(
        [
            (None, 0, (("os.path", "osp"),)),
            ("", 1, (("helpers", "helpers"),)),
            ("pkg", 2, (("thing", "other"),)),
            (None, 0, (("pytest", ""),)),
            (None, 0, (("json", ""),)),  # nested imports count too
        ],
        key=str,
    )
    assert outline.reads == reads(tree)
    assert [(f.name, f.autouse, f.parameters) for f in outline.fixtures] == [
        ("setup", True, ("tmp_path", "monkeypatch")),
        ("data", False, ()),
    ]
    assert {"data", "setup", "tmp_path"} <= outline.requests


def test_outlines_are_kept_by_content(tmp_path: Path) -> None:
    path = tmp_path / "outlines.json"
    first = OutlineCache(path)
    outline = first.get(SOURCE)
    assert outline is not None
    assert first.get("def broken(:\n") is None
    first.save()
    again = OutlineCache(path).get(SOURCE)  # read back, not parsed
    assert again is not None
    assert (again.imports, again.reads, again.fixtures, again.requests) == (
        outline.imports,
        outline.reads,
        outline.fixtures,
        outline.requests,
    )
    # What a selection does not use stays for the next ones, not for ever.
    for number in range(KEPT_UNUSED + 1):
        assert number == KEPT_UNUSED or len(OutlineCache(path)._load()) == number + 1
        later = OutlineCache(path)
        later.get(f"x = {number}\n")
        later.save()
    kept = OutlineCache(path)._load()
    assert hashlib.sha256(SOURCE.encode()).hexdigest() not in kept
    assert len(kept) == KEPT_UNUSED + 1
