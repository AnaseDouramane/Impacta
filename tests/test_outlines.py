"""Outlines: what the import-time tracer needs of a file, kept on disk."""

import ast
import hashlib
import time
from pathlib import Path

import pytest

from impacta.bindings import reads
from impacta.outlines import KEPT_UNUSED, OutlineCache, outline_of, worked_out_meanwhile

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


def test_outlines_are_worked_out_while_something_else_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("os.cpu_count", lambda: 2)
    path = tmp_path / "store" / "outlines.json"
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg/one.py").write_text(SOURCE)
    (tmp_path / "pkg/two.py").write_text("def broken(:\n")
    (tmp_path / "pkg/three.py").write_bytes(b"x = '\xff'\n")
    with worked_out_meanwhile(path, tmp_path, ["pkg"]):
        deadline = time.monotonic() + 30
        while not path.is_file() and time.monotonic() < deadline:
            time.sleep(0.01)
    assert list(OutlineCache(path)._load()) == [hashlib.sha256(SOURCE.encode()).hexdigest()]


def test_the_outlines_wait_for_nobody(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "outlines.json"
    (tmp_path / "one.py").write_text(SOURCE)
    monkeypatch.setattr("os.cpu_count", lambda: 1)  # the tests need it
    with worked_out_meanwhile(path, tmp_path, ["."]):
        pass
    assert not path.exists()
    # Where nothing can be written, the run goes on as if nothing happened.
    monkeypatch.setattr("os.cpu_count", lambda: 2)
    (tmp_path / "file").write_text("")
    with worked_out_meanwhile(tmp_path / "file" / "outlines.json", tmp_path, ["."]):
        time.sleep(0.05)
