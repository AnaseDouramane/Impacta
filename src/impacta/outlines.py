"""What the import-time tracer needs of a file, kept on disk by content.

Following a changed name visits every module and test file that may import
it, on every selection. Most of them never name it: the tracer only needs to
know that much, plus what each file imports and which fixtures it defines.
An outline holds those, so a file is parsed only when it may read a changed
binding, and an unchanged file is read from the outline kept for its content.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import tempfile
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from impacta import hints
from impacta.bindings import reads
from impacta.calling import Part, Summary, summary
from impacta.keeping import Keeper, keepers
from impacta.parsing import parse
from impacta.references import python_files

OUTLINES = "outlines.json"  # in the store
OUTLINE_VERSION = 16
# An outline is dropped when so many saves passed without using it: which ones a
# selection needs depends on the change, and the next may need the others.
KEPT_UNUSED = 20
_UNUSED = "unused"

Reads = tuple[frozenset[str], dict[str, frozenset[str | None]]]
# (module or None for `import x`, level, ((name, alias), ...)); alias "" when none.
RawImport = tuple[str | None, int, tuple[tuple[str, str], ...]]


@dataclass(frozen=True)
class FixtureOutline:
    name: str
    autouse: bool
    parameters: tuple[str, ...]
    reads: Reads


@dataclass
class Outline:
    """A file's imports, the names and attributes it reads, and its fixtures."""

    imports: list[RawImport]
    reads: Reads
    fixtures: list[FixtureOutline]
    # Every parameter name and every string in a decorator, anywhere in the file:
    # a test can only ask for a fixture through one of them.
    requests: frozenset[str]
    keepers: tuple[Keeper, ...] = ()  # its functions that keep the value they make
    summary: Summary = field(default_factory=Summary)
    hint_lines: frozenset[int] = frozenset()  # see impacta.hints
    handed: frozenset[tuple[str, str]] = frozenset()
    worked_out: dict[object, Any] = field(default_factory=dict, compare=False, repr=False)


def outline_of(tree: ast.Module) -> Outline:
    """The outline of a parsed file."""
    imports: list[RawImport] = []
    fixtures: list[FixtureOutline] = []
    requests: set[str] = set()
    pending: list[ast.AST] = [tree]
    while pending:
        for node in ast.iter_child_nodes(pending.pop()):
            if not isinstance(node, ast.stmt | ast.excepthandler | ast.match_case):
                continue
            pending.append(node)
            if isinstance(node, ast.ImportFrom):
                imports.append(
                    (
                        node.module or "",
                        node.level,
                        tuple((a.name, a.asname or a.name) for a in node.names),
                    )
                )
            elif isinstance(node, ast.Import):
                imports.append((None, 0, tuple((a.name, a.asname or "") for a in node.names)))
            elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                parameters = _parameters(node)
                requests.update(parameters)
                for decorator in node.decorator_list:
                    requests.update(
                        part.value
                        for part in ast.walk(decorator)
                        if isinstance(part, ast.Constant) and isinstance(part.value, str)
                    )
                autouse = _fixture(node)
                if autouse is not None:
                    fixtures.append(FixtureOutline(node.name, autouse, parameters, reads(node)))
    return Outline(
        imports,
        reads(tree),
        fixtures,
        frozenset(requests),
        tuple(keepers(tree)),
        summary(tree),
        hints.reading_lines(tree),
        hints.handed(tree),
    )


def _fixture(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool | None:
    """Whether a fixture is autouse; None when the function is no fixture.

    ``autouse=`` anything but a literal false may be on: it counts as on.
    """
    for decorator in function.decorator_list:
        call = decorator.func if isinstance(decorator, ast.Call) else decorator
        name = call.attr if isinstance(call, ast.Attribute) else getattr(call, "id", "")
        if name == "fixture":
            return isinstance(decorator, ast.Call) and any(
                keyword.arg == "autouse"
                and not (isinstance(keyword.value, ast.Constant) and not keyword.value.value)
                for keyword in decorator.keywords
            )
    return None


def _parameters(function: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[str, ...]:
    args = function.args
    return tuple(a.arg for a in (*args.posonlyargs, *args.args, *args.kwonlyargs))


class OutlineCache:
    """Outlines by the hash of the source they come from, on disk between selections."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._raw: dict[str, Any] | None = None
        self._outlines: dict[str, Outline] = {}
        self._used: set[str] = set()
        self._new: set[str] = set()

    def get(self, source: str) -> Outline | None:
        """The outline of ``source``: kept, or worked out (None when it does not parse)."""
        key = hashlib.sha256(source.encode("utf-8", "surrogatepass")).hexdigest()
        self._used.add(key)
        outline = self._outlines.get(key)
        if outline is not None:
            return outline
        raw = self._load().get(key)
        if raw is not None:
            try:
                outline = _decode(raw)
            except (KeyError, TypeError, ValueError, IndexError):
                outline = None
        if outline is None:
            try:
                outline = outline_of(parse(source))
            except (SyntaxError, ValueError):
                return None
            self._new.add(key)
        self._outlines[key] = outline
        return outline

    def save(self) -> None:
        """Write the outlines worked out, atomically, with those kept before."""
        if self.path is None or not self._new:
            return
        entries = {key: _encode(self._outlines[key]) for key in self._new}
        for key, raw in self._load().items():
            if key in entries or not isinstance(raw, dict):
                continue
            unused = 0 if key in self._used else int(raw.get(_UNUSED, 0)) + 1
            if unused <= KEPT_UNUSED:
                entries[key] = {**raw, _UNUSED: unused}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(dir=self.path.parent, prefix=".outlines-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            # In one piece: json.dump writes the same text many times slower.
            handle.write(
                json.dumps({"version": OUTLINE_VERSION, "entries": entries}, separators=(",", ":"))
            )
        Path(temp).replace(self.path)
        self._raw = entries
        self._new.clear()

    def _load(self) -> dict[str, Any]:
        if self._raw is None:
            self._raw = {}
            if self.path is not None:
                try:
                    payload = json.loads(self.path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    payload = {}
                if isinstance(payload, dict) and payload.get("version") == OUTLINE_VERSION:
                    entries = payload.get("entries")
                    if isinstance(entries, dict):
                        self._raw = entries
        return self._raw


def _encode_reads(value: Reads) -> list[Any]:
    names, attributes = value
    return [
        sorted(names),
        {k: sorted(v, key=lambda r: (r is None, r or "")) for k, v in attributes.items()},
    ]


def _decode_reads(raw: list[Any]) -> Reads:
    return frozenset(raw[0]), {k: frozenset(v) for k, v in raw[1].items()}


def _encode(outline: Outline) -> dict[str, Any]:
    return {
        "i": [
            [module, level, [list(pair) for pair in names]]
            for module, level, names in outline.imports
        ],
        "r": _encode_reads(outline.reads),
        "f": [
            [f.name, f.autouse, list(f.parameters), _encode_reads(f.reads)]
            for f in outline.fixtures
        ],
        "q": sorted(outline.requests),
        "b": outline.summary.bases,
        "m": {name: sorted(kinds) for name, kinds in outline.summary.made.items()},
        "g": sorted(outline.summary.given),
        "p": [[p.owner, p.name, p.first, p.last] for p in outline.summary.parts],
        "k": [
            [
                *(keeper.kind, keeper.owner, keeper.name, keeper.first, keeper.last),
                *(hex(keeper.stores), hex(keeper.decides), sorted(keeper.state)),
                *(keeper.many, keeper.in_object),
            ]
            for keeper in outline.keepers
        ],
        "h": sorted(outline.hint_lines),
        "n": [list(pair) for pair in sorted(outline.handed)],
    }


def _decode(raw: dict[str, Any]) -> Outline:
    return Outline(
        imports=[
            (module, int(level), tuple((str(n), str(a)) for n, a in names))
            for module, level, names in raw["i"]
        ],
        reads=_decode_reads(raw["r"]),
        fixtures=[
            FixtureOutline(str(name), bool(autouse), tuple(parameters), _decode_reads(r))
            for name, autouse, parameters, r in raw["f"]
        ],
        requests=frozenset(raw["q"]),
        summary=Summary(
            parts=tuple(Part(owner, name, *lines) for owner, name, *lines in raw["p"]),
            bases={name: tuple(bases) for name, bases in raw["b"].items()},
            made={name: frozenset(kinds) for name, kinds in raw["m"].items()},
            given=frozenset(raw["g"]),
        ),
        keepers=tuple(
            Keeper(
                *(kind, owner, name, int(first), int(last), int(stores, 16), int(decides, 16)),
                state=frozenset(state),
                many=bool(many),
                in_object=bool(in_object),
            )
            for kind, owner, name, first, last, stores, decides, state, many, in_object in raw["k"]
        ),
        hint_lines=frozenset(raw["h"]),
        handed=frozenset((str(called), str(name)) for called, name in raw["n"]),
    )


@contextmanager
def worked_out_meanwhile(path: Path, root: Path, folders: Iterable[str]) -> Iterator[None]:
    """Work out the outlines of the files in ``folders`` while the block waits.

    The first selection after a recording needs them all, which takes seconds on a big
    project. What is not done when the block ends is left to that selection: the block
    does not wait for the rest, nor fails for it.
    """
    if (os.cpu_count() or 1) < 2:
        yield  # the tests need the only processor
        return
    ended = threading.Event()

    def work() -> None:
        cache = OutlineCache(path)
        with suppress(OSError, RecursionError):
            for file in python_files(root, folders):
                if ended.is_set():
                    break
                with suppress(OSError, UnicodeDecodeError):
                    cache.get((root / file).read_text(encoding="utf-8"))
            cache.save()

    worker = threading.Thread(target=work, name="impacta-outlines", daemon=True)
    worker.start()
    try:
        yield
    finally:
        ended.set()
        worker.join()
