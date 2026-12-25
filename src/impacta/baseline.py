"""The project as the coverage map last saw it, and what changed since.

The map keeps a manifest of the project's files (path, content hash, size and
modification time) and the text of each file, as they were when its coverage
was recorded. Comparing that manifest with the files on disk tells what
changed, and diffing the stored text with the current one tells which lines
changed, in the map's own numbering. None of it needs git: a project that is
not a repository, or changes that were never committed, work the same way.
"""

from __future__ import annotations

import ast
import difflib
import hashlib
import io
import itertools
import os
import re
import stat as _stat
import subprocess
import tempfile
import tokenize
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import cast

from impacta.git import ChangedFile, FileLineChanges, GitError, run_git
from impacta.imports import is_type_checking
from impacta.parsing import definitions, parse
from impacta.reaching import reaching

# Directories that never hold project files worth tracking.
SKIPPED_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".tox",
        ".nox",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        "site-packages",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".hypothesis",
        ".eggs",
        "build",
        "dist",
        "htmlcov",
    }
)
# Text kept for diffing; bigger files count as changed everywhere when they change.
MAX_TEXT_BYTES = 1024 * 1024
# Files git ignores can be of any size: bigger ones are not read to be hashed.
MAX_HASHED_BYTES = 32 * 1024 * 1024


@dataclass(frozen=True)
class FileState:
    """One project file, as seen at some point."""

    sha: str
    size: int
    mtime_ns: int


Manifest = dict[str, FileState]


def stamp(stat: os.stat_result) -> int:
    """When a file last changed, in a form no edit can put back.

    The modification time can be set to anything (``touch -d``, ``os.utime``),
    so an edit that keeps the size and restores it would look like no edit.
    The status-change time cannot be set: every write, and every change of the
    modification time, moves it to now. Windows has no such time (its
    ``st_ctime`` is the creation time), so there the modification time is used.
    """
    return stat.st_mtime_ns if os.name == "nt" else stat.st_ctime_ns


def content_sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def scan(
    root: Path,
    previous: Mapping[str, FileState] | None = None,
    *,
    skip: Iterable[str] = (),
    outside: Iterable[str] = (),
    extra: Iterable[str] = (),
) -> Manifest:
    """Hash every project file under ``root``.

    A file whose size and change time (``stamp``) match ``previous`` keeps its
    old hash without being read again, the way git's index does. Files git
    ignores are left out when ``root`` is a repository; otherwise the usual
    tool and environment directories are. ``skip`` names more directories
    (relative to ``root``) to leave out, such as Impacta's own store.
    ``outside`` names folders beyond ``root`` to include too (``../core/src``:
    another package of the same monorepo); their files keep the ``../`` path.
    ``extra`` names files to include though git ignores them.
    """
    previous = previous or {}
    skipped = {s.strip("/") for s in skip}
    more = set(extra)
    return _hashed(root, _stat_files(root, skipped, outside, more), previous, more)


def scan_only(root: Path, paths: Iterable[str], previous: Mapping[str, FileState]) -> Manifest:
    """Hash just ``paths``, those that exist, as ``scan`` does its ``extra`` files."""
    paths = set(paths)
    return _hashed(root, _stat_each(root, sorted(paths)), previous, paths)


def _hashed(
    root: Path,
    files: Iterable[tuple[str, os.stat_result]],
    previous: Mapping[str, FileState],
    unread: Collection[str],
) -> Manifest:
    """The state of each file; a big one among ``unread`` is not read to know it."""
    manifest: Manifest = {}
    for relative, stat in files:
        old = previous.get(relative)
        if old is not None and old.size == stat.st_size and old.mtime_ns == stamp(stat):
            manifest[relative] = old
            continue
        if stat.st_size > MAX_HASHED_BYTES and relative in unread:
            # A model, a database: told apart by when it was written.
            sha = content_sha(f"{stat.st_size}:{stamp(stat)}".encode())
            manifest[relative] = FileState(sha, stat.st_size, stamp(stat))
            continue
        try:
            with open(os.path.join(root, relative), "rb") as handle:
                data = handle.read()
        except OSError:
            continue
        manifest[relative] = FileState(content_sha(data), stat.st_size, stamp(stat))
    return manifest


def _stat_files(
    root: Path, skipped: set[str], outside: Iterable[str], extra: Iterable[str] = ()
) -> Iterator[tuple[str, os.stat_result]]:
    """Each project file with its ``stat``: one system call a file, no ``Path`` objects."""
    files = _all_files(root, skipped, outside)
    yield from _stat_each(root, dict.fromkeys(itertools.chain(files, sorted(extra))))


def _stat_each(root: Path, files: Iterable[str]) -> Iterator[tuple[str, os.stat_result]]:
    base = os.path.join(root, "")
    for relative in files:
        try:
            stat = os.stat(base + relative)
        except OSError:
            continue
        if _stat.S_ISREG(stat.st_mode):
            yield relative, stat
        elif _stat.S_ISDIR(stat.st_mode):
            yield from _stat_inside(root, relative.rstrip("/"))


def _stat_inside(root: Path, folder: str) -> Iterator[tuple[str, os.stat_result]]:
    """The files of a folder git lists as one entry: a submodule, or a link to a folder.

    A link to a folder of the project itself adds nothing: its files are there.
    """
    path = os.path.join(root, folder)
    if os.path.islink(path) and Path(path).resolve().is_relative_to(root.resolve()):
        return
    for relative, stat in _stat_files(Path(path), set(), ()):
        yield f"{folder}/{relative}", stat


def _all_files(root: Path, skipped: set[str], outside: Iterable[str]) -> Iterator[str]:
    yield from _project_files(root, skipped)
    for folder in outside:
        base = root / folder
        if not base.is_dir():
            continue
        for relative in _project_files(base, set()):
            yield f"{folder.rstrip('/')}/{relative}"


def _project_files(root: Path, skipped: set[str]) -> Iterator[str]:
    for path in _listed_files(root, skipped):
        name = path.rpartition("/")[2]
        # What coverage.py leaves, written again by each run that measures.
        if name != ".coverage" and not name.startswith(".coverage."):
            yield path


def _listed_files(root: Path, skipped: set[str]) -> Iterator[str]:
    try:
        # Run in root, ls-files lists paths relative to it, even in a subdirectory of the repo.
        output = run_git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
    except GitError:
        yield from _walk(root, root, skipped)
        return
    for name in sorted(set(filter(None, output.split("\0")))):
        parts = name.split("/")
        if any(part in SKIPPED_DIRS for part in parts[:-1]):
            continue
        if any(name == s or name.startswith(f"{s}/") for s in skipped):
            continue
        yield name  # files only: the caller's stat drops folders (submodules) and deleted files


def _walk(root: Path, directory: Path | str, skipped: set[str], prefix: str = "") -> Iterator[str]:
    try:
        entries = sorted(os.scandir(directory), key=lambda e: e.name)
    except OSError:
        return
    for entry in entries:
        relative = prefix + entry.name
        if entry.is_dir(follow_symlinks=False):
            if entry.name in SKIPPED_DIRS or entry.name.endswith(".egg-info"):
                continue
            if relative in skipped or os.path.isfile(os.path.join(entry.path, "pyvenv.cfg")):
                continue
            yield from _walk(root, entry.path, skipped, relative + "/")
        elif entry.is_file(follow_symlinks=False):
            yield relative


def stat_all(
    root: Path,
    *,
    skip: Iterable[str] = (),
    outside: Iterable[str] = (),
    extra: Iterable[str] = (),
) -> dict[str, tuple[int, int]]:
    """Size and modification time of every project file: a cheap way to notice edits."""
    skipped = {s.strip("/") for s in skip}
    return {
        relative: (stat.st_size, stamp(stat))
        for relative, stat in _stat_files(root, skipped, outside, extra)
    }


def changed_files(old: Mapping[str, FileState], new: Mapping[str, FileState]) -> list[ChangedFile]:
    """Files added, modified or deleted between two manifests, sorted by path.

    A rename shows as a deletion and an addition, which selects at least as
    much as following it would.
    """
    changes = [
        ChangedFile(path, "modified")
        for path in old.keys() & new.keys()
        if old[path].sha != new[path].sha
    ]
    changes += [ChangedFile(path, "added") for path in new.keys() - old.keys()]
    changes += [ChangedFile(path, "deleted") for path in old.keys() - new.keys()]
    return sorted(changes, key=lambda change: change.path)


RENAME_SIMILARITY = 0.5  # git's default
_MAX_RENAME_PAIRS = 400


def find_renames(
    old: Mapping[str, FileState],
    new: Mapping[str, FileState],
    read_old: Callable[[str], str | None],
    read_new: Callable[[str], str | None],
) -> dict[str, str]:
    """Files that moved: new path -> old path, as ``git diff --find-renames`` pairs them.

    A deleted and an added file pair up when at least half their lines are
    the same (an identical file always does). Following a move keeps the
    coverage recorded for its lines, instead of treating every line as new.
    """
    deleted = sorted(old.keys() - new.keys())
    added = sorted(new.keys() - old.keys())
    if not deleted or not added:
        return {}
    renames: dict[str, str] = {}
    by_sha: dict[str, list[str]] = {}
    for path in deleted:
        by_sha.setdefault(old[path].sha, []).append(path)
    for path in added:
        same = by_sha.get(new[path].sha)
        if same:
            renames[path] = same.pop(0)
    left_old = [p for p in deleted if p not in renames.values()]
    left_new = [p for p in added if p not in renames]
    if len(left_old) * len(left_new) > _MAX_RENAME_PAIRS:
        return renames
    scored: list[tuple[float, str, str]] = []
    texts_old = {p: read_old(p) for p in left_old}
    for new_path in left_new:
        new_text = read_new(new_path)
        if new_text is None:
            continue
        for old_path, old_text in texts_old.items():
            if old_text is None or PurePosixPath(old_path).suffix != PurePosixPath(new_path).suffix:
                continue
            score = similarity(old_text, new_text)
            if score >= RENAME_SIMILARITY:
                scored.append((score, new_path, old_path))
    for _, new_path, old_path in sorted(scored, reverse=True):
        if new_path not in renames and old_path not in renames.values():
            renames[new_path] = old_path
    return renames


def similarity(old_text: str, new_text: str) -> float:
    """Share of lines the two texts have in common, from 0 to 1."""
    old, new = _lines(old_text), _lines(new_text)
    if not old and not new:
        return 1.0
    return difflib.SequenceMatcher(None, old, new, autojunk=False).ratio()


def decode(data: bytes | None) -> str | None:
    if data is None or len(data) > MAX_TEXT_BYTES:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


_NEWLINE = re.compile(r"\r\n|\r|\n")


def _lines(text: str) -> list[str]:
    """Lines as Python numbers them: ``\r\n``, ``\r`` and ``\n`` end a line.

    ``str.splitlines`` also splits on form feeds and other separators that
    Python source can hold inside a line, which would shift line numbers;
    splitting on ``\n`` alone would miss a lone ``\r``, which Python (and
    Jinja, for templates the map measures) counts as a line end.
    """
    lines = _NEWLINE.split(text)
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def line_changes(
    path: str,
    old_text: str | None,
    new_text: str | None,
    *,
    old_size: int | None,
    new_size: int | None,
    old_path: str | None = None,
    opcodes: list[Opcode] | None = None,
) -> FileLineChanges:
    """The lines that changed in one file, encoded as ``git diff -U0`` would give them.

    ``old_size`` and ``new_size`` are the file's size before and after, None
    when it did not exist; ``old_path`` is where it was, if it moved.
    ``old_lines`` count in the old file and ``new_lines`` in the new one. A
    pure insertion touches no old line, so the old lines around it stand in
    for it. A side whose text cannot be read (binary, or too big to keep)
    counts as changed on every line.
    """
    change = FileLineChanges(
        old_path=(old_path or path) if old_size is not None else None,
        new_path=path if new_size is not None else None,
    )
    unreadable = old_text is None or new_text is None
    if old_size is not None and unreadable:
        change.old_lines = _every_line(old_text, old_size)
    if new_size is not None and (unreadable or old_size is None):
        change.new_lines = _every_line(new_text, new_size)
    if old_size is None or new_size is None or old_text is None or new_text is None:
        return change
    opcodes = _code_diff(path, old_text, new_text, opcodes)
    python = _is_python(path)
    blocks = _blocks(old_text) if python else None
    # Lines that are no code: the change may be one comment for another.
    old_trivia = (python_trivia(old_text) if python else None) or set()
    new_trivia = (python_trivia(new_text) if python else None) or set()
    new_lines: list[str] | None = None
    reached, placed = _reaching(old_text, new_text, opcodes) if python else (set(), set())
    change.old_lines |= reached
    unrun = _only_type_checked(new_text) if python else set()
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "equal":
            continue
        added = set(range(j1 + 1, j2 + 1)) - new_trivia
        if python and not added and old_trivia.issuperset(range(i1 + 1, i2 + 1)):
            continue  # only comments and blank lines: nothing runs differently
        if i2 > i1:
            change.old_lines.update(range(i1 + 1, i2 + 1))
        elif added and placed >= added:
            pass  # inside a function: what it stands on is among the lines reached
        elif added and unrun >= added:
            pass  # nobody gets there: the lines around it say nothing
        elif blocks is not None:  # pure insertion after old line i1
            if new_lines is None:
                new_lines = new_text.splitlines()
            change.old_lines.update(blocks.around(i1, _indent_of(new_lines, j1 + 1)))
        else:
            change.old_lines.update(n for n in (i1, i1 + 1) if n > 0)
        change.new_lines.update(range(j1 + 1, j2 + 1))
    return change


def _reaching(old_text: str, new_text: str, opcodes: list[Opcode]) -> tuple[set[int], set[int]]:
    """The old lines run by the tests that get to what changed inside functions,
    and the new lines they stand for."""
    try:
        old, new = parse(old_text), parse(new_text)
    except (SyntaxError, ValueError):
        return set(), set()
    deleted: set[int] = set()
    added: set[int] = set()
    kept: dict[int, int] = {}
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "equal":
            kept.update(zip(range(j1 + 1, j2 + 1), range(i1 + 1, i2 + 1), strict=True))
        else:
            deleted.update(range(i1 + 1, i2 + 1))
            added.update(range(j1 + 1, j2 + 1))
    deleted -= python_trivia(old_text) or set()
    added -= python_trivia(new_text) or set()
    return reaching(old, new, deleted, added, kept)


def _is_python(path: str) -> bool:
    return path.endswith((".py", ".pyi"))


def _code_diff(
    path: str, old_text: str, new_text: str, opcodes: list[Opcode] | None
) -> list[Opcode]:
    """The diff that says both which lines changed and where the others are now.

    A line that selection takes as unchanged must keep its tests in the map: one
    that did not would lose them for good, since none of them runs again.
    """
    if opcodes is None:
        opcodes = diff_many([(old_text, new_text)])[0]
    return _without_comments(old_text, new_text, opcodes) if _is_python(path) else opcodes


def _without_comments(old_text: str, new_text: str, opcodes: list[Opcode]) -> list[Opcode]:
    """A diff of Python code where a line is the same when only its comment changed."""
    old, new = _lines(old_text), _lines(new_text)
    commented = [
        tag == "replace"
        and max(i2 - i1, j2 - j1) <= _FEW_LINES
        and any("#" in line for line in (*old[i1:i2], *new[j1:j2]))
        for tag, i1, i2, j1, j2 in opcodes
    ]
    if not any(commented):
        return opcodes
    inside = _inside_strings(old_text), _inside_strings(new_text)
    found: list[Opcode] = []
    for opcode, rewrite in zip(opcodes, commented, strict=True):
        _, i1, i2, j1, j2 = opcode
        if not rewrite:
            found.append(opcode)
            continue
        was, now = (
            [
                lines[n] if strings is None or n + 1 in strings else _code_of(lines[n], n + 1)
                for n in range(start, end)
            ]
            for lines, strings, start, end in ((old, inside[0], i1, i2), (new, inside[1], j1, j2))
        )
        found += [
            (tag, i1 + a1, i1 + a2, j1 + b1, j1 + b2) for tag, a1, a2, b1, b2 in _difflib(was, now)
        ]
    return found


_FEW_LINES = 500  # a longer change is taken as it is


def _inside_strings(text: str) -> set[int] | None:
    """The lines of the strings that go on over several lines, None if it does not parse."""
    try:
        tree = parse(text)
    except (SyntaxError, ValueError):
        return None
    return {
        number
        for node in _strings(tree)
        for number in range(node.lineno, (node.end_lineno or node.lineno) + 1)
    }


def _code_of(line: str, number: int) -> str:
    """A line without the comment that ends it, when it can be told by itself."""
    if "#" not in line or (number <= 2 and _CODING.match(line)):
        return line
    code = line.lstrip()
    # Out of its statement, a line often ends in an error: only after its comment does it matter.
    with suppress(tokenize.TokenError, SyntaxError):
        for token in tokenize.generate_tokens(io.StringIO(code).readline):
            if token.type == tokenize.COMMENT:
                return line[: len(line) - len(code) + token.start[1]].rstrip()
    return line


def _only_type_checked(text: str) -> set[int]:
    """The lines at the top level of a file that only a type checker reads.

    Those under ``if TYPE_CHECKING:``, and that line itself when it has no ``else``.
    """
    if "TYPE_CHECKING" not in text:
        return set()
    try:
        tree = parse(text)
    except (SyntaxError, ValueError):
        return set()
    lines: set[int] = set()
    for statement in tree.body:
        if isinstance(statement, ast.If) and is_type_checking(statement.test):
            first = statement.body[0].lineno if statement.orelse else statement.lineno
            last = statement.body[-1]
            lines.update(range(first, (last.end_lineno or last.lineno) + 1))
    return lines


def _indent_of(lines: list[str], number: int) -> int | None:
    """The indentation of line ``number`` (1-based) of ``lines``, None past the end."""
    if not 1 <= number <= len(lines):
        return None
    line = lines[number - 1]
    return len(line) - len(line.lstrip())


@dataclass
class _Blocks:
    """Where function bodies start and definitions begin, in a Python file.

    Lines of code inserted between two old lines run when the code around
    them runs; the old lines on both sides stand in for them. Two of those
    neighbours do not: a ``def`` header (it runs when the function is
    defined, the new code when it is called) and the first line of the next
    definition (the new code ends the block before it).
    """

    # A line of a function's header -> lines of its first statement, docstring aside.
    body_start: dict[int, set[int]]
    # First line of a definition (decorators included) -> its indentation.
    definition: dict[int, int]

    def around(self, after: int, indent: int | None) -> set[int]:
        lines = {n for n in (after, after + 1) if n > 0}
        if after in self.body_start:
            return self.body_start[after]
        column = self.definition.get(after + 1)
        if column is not None and indent is not None and indent > column:
            lines.discard(after + 1)
        return lines or {n for n in (after, after + 1) if n > 0}


def _blocks(text: str) -> _Blocks | None:
    try:
        tree = parse(text)
    except (SyntaxError, ValueError):
        return None
    body_start: dict[int, set[int]] = {}
    definition: dict[int, int] = {}
    for node in definitions(tree):
        first = min([node.lineno, *(d.lineno for d in node.decorator_list)])
        definition[first] = node.col_offset
        if isinstance(node, ast.ClassDef) or node.body[0].lineno <= node.lineno:
            continue  # a class body runs at import; a one-line def has no header line of its own
        body = node.body
        if _is_docstring(body[0]):
            body = body[1:]
        if not body:
            continue  # only a docstring: keep both neighbours
        statement = body[0]
        start = min(
            [statement.lineno, *(d.lineno for d in getattr(statement, "decorator_list", []))]
        )
        # Anything inserted before the first statement is new body code, run
        # exactly when that statement is (a new parameter line too: the tests
        # that run the function are its callers).
        for line in range(node.lineno, node.body[0].lineno):
            body_start[line] = set(range(start, statement.lineno + 1))
    return _Blocks(body_start, definition)


def _is_docstring(statement: ast.stmt) -> bool:
    return (
        isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Constant)
        and isinstance(statement.value.value, str)
    )


def _every_line(text: str | None, size: int) -> set[int]:
    count = max(len(_lines(text)), 1) if text is not None else min(size, 200_000) + 1
    return set(range(1, count + 1))


Opcode = tuple[str, int, int, int, int]
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def diff_many(pairs: list[tuple[str, str]]) -> list[list[Opcode]]:
    """How each old text turns into its new one, as difflib opcodes.

    The same diff git would show, when git is installed: its algorithm keeps
    a change where people expect it, which matters for precision (difflib
    sometimes marks a neighbouring line). Selection and renumbering both use
    this, so they always agree on which lines changed. All the pairs go to
    one ``git diff --no-index`` call, so many files cost one process.
    """
    split = [(_lines(old), _lines(new)) for old, new in pairs]
    result: list[list[Opcode] | None] = [
        [("equal", 0, len(old), 0, len(new))] if old == new else None for old, new in split
    ]
    pending = [index for index, value in enumerate(result) if value is None]
    hunks = _git_hunks({index: split[index] for index in pending}) if pending else {}
    for index in pending:
        old, new = split[index]
        found = hunks.get(index) if hunks is not None else None
        result[index] = _from_hunks(found, len(old), len(new)) if found else _difflib(old, new)
    return [opcodes or [] for opcodes in result]


def _difflib(old: list[str], new: list[str]) -> list[Opcode]:
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    return [(str(tag), i1, i2, j1, j2) for tag, i1, i2, j1, j2 in matcher.get_opcodes()]


def _from_hunks(hunks: list[tuple[int, int, int, int]], old: int, new: int) -> list[Opcode]:
    opcodes: list[Opcode] = []
    i = j = 0
    for old_start, old_count, new_start, new_count in hunks:
        # git numbers a pure insertion or deletion after the line it follows.
        i1 = old_start - 1 if old_count else old_start
        j1 = new_start - 1 if new_count else new_start
        if i1 > i:
            opcodes.append(("equal", i, i1, j, j + (i1 - i)))
        tag = "replace" if old_count and new_count else ("delete" if old_count else "insert")
        opcodes.append((tag, i1, i1 + old_count, j1, j1 + new_count))
        i, j = i1 + old_count, j1 + new_count
    if i < old:
        opcodes.append(("equal", i, old, j, new))
    return opcodes


def _git_hunks(
    pairs: Mapping[int, tuple[list[str], list[str]]],
) -> dict[int, list[tuple[int, int, int, int]]] | None:
    """``git diff --no-index -U0`` of each pair, in one call; None when git cannot run."""
    with tempfile.TemporaryDirectory(prefix="impacta-diff-") as tmp:
        before, after = Path(tmp) / "a", Path(tmp) / "b"
        before.mkdir()
        after.mkdir()
        for index, (old, new) in pairs.items():
            (before / str(index)).write_text("".join(f"{x}\n" for x in old), encoding="utf-8")
            (after / str(index)).write_text("".join(f"{x}\n" for x in new), encoding="utf-8")
        try:
            result = subprocess.run(
                [
                    "git",
                    "-c",
                    "core.quotePath=false",
                    "diff",
                    "--no-index",
                    "--no-renames",
                    "--no-color",
                    "--no-ext-diff",
                    "--diff-algorithm=myers",
                    "-U0",
                    str(before),
                    str(after),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        except OSError:
            return None
    if result.returncode not in (0, 1):
        return None
    hunks: dict[int, list[tuple[int, int, int, int]]] = {}
    current: int | None = None
    for line in result.stdout.splitlines():
        if line.startswith("+++ "):
            name = line.rstrip().rsplit("/", 1)[-1]
            current = int(name) if name.isdigit() else None
            if current is not None:
                hunks.setdefault(current, [])
            continue
        match = _HUNK.match(line)
        if match and current is not None:
            hunks[current].append(
                (
                    int(match[1]),
                    int(match[2] if match[2] is not None else 1),
                    int(match[3]),
                    int(match[4] if match[4] is not None else 1),
                )
            )
    return hunks


def line_map(
    path: str, old_text: str, new_text: str, opcodes: list[Opcode] | None = None
) -> dict[int, int]:
    """Where each unchanged line of the old text is in the new one (1-based)."""
    mapping: dict[int, int] = {}
    for tag, i1, i2, j1, _ in _code_diff(path, old_text, new_text, opcodes):
        if tag == "equal":
            for offset in range(i2 - i1):
                mapping[i1 + offset + 1] = j1 + offset + 1
    return mapping


def unified_diff(path: str, old_text: str | None, new_text: str | None, context: int = 2) -> str:
    """A readable diff of one file, like ``git diff`` prints it."""
    old = (old_text or "").splitlines(keepends=True)
    new = (new_text or "").splitlines(keepends=True)
    return "".join(difflib.unified_diff(old, new, f"a/{path}", f"b/{path}", n=context))


# PEP 263: how an encoding declaration on the first two lines looks.
_CODING = re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*[-\w.]+")


def python_trivia(text: str) -> set[int] | None:
    """Lines of Python source that are blank or only a comment, None if it does not tokenize.

    A line inside a string that spans lines is not trivia, even when blank or
    starting with "#": it is part of the string's value. Nor is an encoding
    declaration, which changes how the file reads.
    """
    lines = _lines(text)
    candidates = {number for number in range(1, len(lines) + 1) if _maybe_trivia(lines, number)}
    if not candidates:
        return candidates
    try:
        tree = parse(text)
    except (SyntaxError, ValueError):
        return _trivia_by_tokens(text, candidates)  # syntax newer than this Python's
    # Strings over several lines, from the parse each selection shares (an
    # implicit concatenation counts whole: a comment between its parts too).
    for node in _strings(tree):
        end = node.end_lineno or node.lineno
        if end > node.lineno:
            candidates.difference_update(range(node.lineno, end + 1))
    return candidates


def _trivia_by_tokens(text: str, candidates: set[int]) -> set[int] | None:
    try:
        # newline=None reads "\r" and "\r\n" as line ends, as Python does.
        for token in tokenize.generate_tokens(io.StringIO(text, newline=None).readline):
            start, end = token.start[0], token.end[0]
            if end > start:  # a string (or f-string part) over several lines
                candidates.difference_update(range(start, end + 1))
    except (tokenize.TokenError, SyntaxError, IndentationError):
        return None
    return candidates


def _maybe_trivia(lines: list[str], number: int) -> bool:
    """Whether line ``number`` reads blank or as a comment, before strings are known."""
    if not 1 <= number <= len(lines):
        return False
    line = lines[number - 1]
    if not line.strip():
        return True
    return line.lstrip().startswith("#") and not (number <= 2 and _CODING.match(line))


def _strings(tree: ast.AST) -> list[ast.expr]:
    """The strings of a file that go on over several lines, found once and kept."""
    found = getattr(tree, "_impacta_strings", None)
    if found is None:
        kinds = tuple(
            k for k in (ast.Constant, ast.JoinedStr, getattr(ast, "TemplateStr", None)) if k
        )
        found = []
        pending = [tree]
        while pending:
            for node in ast.iter_child_nodes(pending.pop()):
                line = getattr(node, "lineno", None)
                decorated = getattr(node, "decorator_list", None)  # from lines above its own
                if line and line == getattr(node, "end_lineno", None) and not decorated:
                    continue  # on one line, and so is all it holds
                pending.append(node)
                if isinstance(node, kinds) and (
                    not isinstance(node, ast.Constant) or isinstance(node.value, str | bytes)
                ):
                    found.append(node)
        tree._impacta_strings = found  # type: ignore[attr-defined]
    return cast(list[ast.expr], found)
