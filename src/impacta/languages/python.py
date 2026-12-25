"""Python with pytest: the language Impacta was built for."""

from __future__ import annotations

import ast
import re
import sys
import threading
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from pathlib import Path, PurePosixPath

from impacta import discovery, rules
from impacta.bindings import (
    _DOCSTRING_CONSUMERS,
    Untraceable,
    _decorator_name,
    state_writes,
)
from impacta.cache import ImportCache
from impacta.calling import functions
from impacta.config import Config
from impacta.coverage import read_coverage_data
from impacta.coverage import run_with_coverage as run_pytest
from impacta.coverage import runs_whole_suite as pytest_runs_whole_suite
from impacta.coverage_select import FunctionSpan
from impacta.discovery import kept
from impacta.git import ChangedFile, FileLineChanges
from impacta.graph import DependencyGraph, Parser, resolve_import
from impacta.import_time import ImportTimeTracer, helper_importers
from impacta.importing import Layout
from impacta.imports import absolute_module, parse_file
from impacta.kept_values import KeptValues
from impacta.languages import Analysis, ContentPair, Language
from impacta.outlines import OUTLINES, OutlineCache
from impacta.parsing import definitions, parse
from impacta.references import python_files
from impacta.release import ReleaseTracer, new_release
from impacta.results import CoverageRun
from impacta.store import CoverageMap, CoverageSnapshot, file_sha
from impacta.test_changes import (
    changed_tests,
    expand_inherited,
    is_test_class,
    module_statements,
    tests_containing,
)


def docstring_lines(source: str, *, read_only: bool = False) -> set[int]:
    """The lines of the module's, its classes' and its functions' docstrings.

    With ``read_only``, only the docstrings of definitions under a decorator
    known to read them (click and typer make one a command's help), where
    the text is behaviour, not documentation.
    """
    try:
        tree = parse(source)
    except SyntaxError:
        return set()
    lines: set[int] = set()
    for node in [tree, *definitions(tree)]:
        if read_only and not any(
            _decorator_name(d) in _DOCSTRING_CONSUMERS for d in getattr(node, "decorator_list", ())
        ):
            continue
        first = node.body[0] if node.body else None
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            lines.update(range(first.lineno, (first.end_lineno or first.lineno) + 1))
    return lines


# Text that shows a project reads docstrings at run time: directly, through
# inspect or pydoc, or through a library that turns docstrings into help.
_DOC_READERS = re.compile(
    r"__doc__|\bgetdoc\b|\bcleandoc\b|\bpydoc\b|\bdocopt\b"
    r"|^\s*(?:import|from)\s+(?:typer|fire|docopt)\b",
    re.MULTILINE,
)


def _read_file(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _reads_docstrings(config: Config) -> bool:
    """Whether any project or test file may read docstrings while the tests run."""
    for path in python_files(config.root, [*config.source_paths, *config.test_paths]):
        try:
            text = (config.root / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if _DOC_READERS.search(text):
            return True
    return False


def inert_signature_lines(old: str, new: str, lines: set[int]) -> set[int]:
    """Changed signature lines whose new version runs nothing new at definition time.

    A ``def`` line runs when the function is defined: it evaluates the
    decorators, the default values and, unless annotations are postponed, the
    annotations. A change that keeps the name and decorators, gives literal
    defaults, and leaves annotations alone (or postponed) evaluates nothing
    that can fail or differ there: only calls see it, and the tests that call
    the function are selected for that. The tests that merely defined it (an
    import in a child process) are not.
    """
    try:
        before, after = parse(old), parse(new)
    except SyntaxError:
        return set()
    postponed = any(
        isinstance(node, ast.ImportFrom)
        and node.module == "__future__"
        and any(alias.name == "annotations" for alias in node.names)
        for node in after.body
    )
    now = _functions(after)
    inert: set[int] = set()
    for name, function in _functions(before).items():
        signature = set(range(function.lineno, function.body[0].lineno))
        touched = lines & signature
        if not touched or function.body[0].lineno <= function.lineno:
            continue
        other = now.get(name)
        if other is None or type(other) is not type(function):
            continue
        if _dump(function.decorator_list) != _dump(other.decorator_list):
            continue
        defaults = [*other.args.defaults, *(d for d in other.args.kw_defaults if d is not None)]
        if not all(_literal(value) for value in defaults):
            continue
        if not postponed and _dump(_annotations(function)) != _dump(_annotations(other)):
            continue
        inert |= touched
    return inert


def _functions(tree: ast.Module) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    """Every function and method by qualified name (``Class.method``, ``outer.inner``)."""
    found: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}

    def visit(statements: list[ast.stmt], prefix: str) -> None:
        for statement in statements:
            if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
                found.setdefault(prefix + statement.name, statement)
                visit(statement.body, f"{prefix}{statement.name}.")
            elif isinstance(statement, ast.ClassDef):
                visit(statement.body, f"{prefix}{statement.name}.")
            elif isinstance(statement, ast.If | ast.Try | ast.With | ast.For | ast.While):
                for field in ("body", "orelse", "finalbody", "handlers"):
                    for part in getattr(statement, field, []):
                        visit(part.body if isinstance(part, ast.ExceptHandler) else [part], prefix)

    visit(tree.body, "")
    return found


def _annotations(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.AST]:
    args = function.args
    every = [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]
    found: list[ast.AST] = [a.annotation for a in every if a is not None and a.annotation]
    if function.returns is not None:
        found.append(function.returns)
    return found


def _dump(nodes: Sequence[ast.AST]) -> str:
    return "|".join(ast.dump(node, include_attributes=False) for node in nodes)


def _literal(node: ast.AST) -> bool:
    """A value that evaluates the same and cannot fail: constants and containers of them."""
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub | ast.UAdd | ast.Not):
        return _literal(node.operand)
    if isinstance(node, ast.Tuple | ast.List | ast.Set):
        return all(_literal(element) for element in node.elts)
    if isinstance(node, ast.Dict):
        return all(k is not None and _literal(k) for k in node.keys) and all(
            _literal(v) for v in node.values
        )
    return False


def function_spans(source: str) -> list[FunctionSpan]:
    """Signature and body lines of every function in ``source``."""
    try:
        tree = parse(source)
    except SyntaxError:
        return []
    spans = []
    for node in definitions(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) or not node.body:
            continue
        first_body_line = node.body[0].lineno
        end = node.end_lineno or first_body_line
        if first_body_line == node.lineno:  # one-liner: def f(): return 1
            continue
        spans.append(
            FunctionSpan(
                name=node.name,
                signature=frozenset(range(node.lineno, first_body_line)),
                body=frozenset(range(first_body_line, end + 1)),
            )
        )
    return spans


def _deleted_functions(tree: ast.Module, after: str) -> set[ast.stmt]:
    """The functions of ``tree`` whose name is nowhere in the text that follows.

    Not one with a decorator that is not pytest's own: it may have done something
    the rest of the file needs, such as filling a table.
    """
    names = set(re.findall(r"\w+", after))
    return {
        node
        for node, _ in functions(tree)
        if node.name not in names
        and all(ast.unparse(d).startswith("pytest.") for d in node.decorator_list)
    }


def import_time_code(tree: ast.Module, without: Collection[ast.stmt] = ()) -> set[str]:
    """What a module runs on import, piece by piece, whatever the order and the layout.

    Of a function only what defining it runs; an import, by name.
    """
    pieces: set[str] = set()

    def visit(statements: list[ast.stmt], place: str) -> None:
        for statement in statements:
            if statement in without:
                continue
            if isinstance(statement, ast.Import | ast.ImportFrom):
                module = getattr(statement, "module", None)
                level = getattr(statement, "level", 0)
                pieces.update(
                    f"{place}import {level} {module} {alias.name} {alias.asname}"
                    for alias in statement.names
                )
            elif isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
                header = [
                    *statement.decorator_list,
                    *statement.args.defaults,
                    *(d for d in statement.args.kw_defaults if d is not None),
                    *_annotations(statement),
                ]
                pieces.add(f"{place}def {statement.name} {_dump(header)}")
            elif isinstance(statement, ast.ClassDef):
                header = [*statement.decorator_list, *statement.bases]
                header += [keyword.value for keyword in statement.keywords]
                pieces.add(f"{place}class {statement.name} {_dump(header)}")
                visit(statement.body, f"{place}{statement.name}.")
            elif not (
                isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant)
            ):
                pieces.add(place + _dump([statement]))

    visit(tree.body, "")
    return pieces


# The reason the coverage map gives for a file whose change runs when it is imported.
IMPORT_TIME = "changes code that runs at import time"
CONFTEST = "conftest.py"


class PythonLanguage(Language):
    """Python modules, tested with pytest and measured with coverage.py."""

    name = "python"
    # Without pytest's testpaths: the usual test folders, or the whole project.
    default_test_paths = ("tests", "test")

    def source_files(self, root: Path, directories: Iterable[str]) -> list[PurePosixPath]:
        return python_files(root, directories)

    def test_files(self, root: Path, test_paths: Iterable[str]) -> list[PurePosixPath]:
        return discovery.discover_test_files(root, test_paths)

    def is_test_file(self, path: PurePosixPath) -> bool:
        return discovery.is_test_file(path)

    def module_for_path(self, path: str, config: Config) -> str | None:
        return discovery.module_for_path(path, config.source_paths, config.root)

    def is_source_file(self, path: str, config: Config) -> bool:
        if PurePosixPath(path).name == CONFTEST:
            return False
        return super().is_source_file(path, config)

    def tests_in_file(self, source: str) -> list[str]:
        try:
            tree = parse(source)
        except SyntaxError:
            return []
        names = []
        for node in module_statements(tree.body):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                if node.name.startswith("test"):
                    names.append(node.name)
            elif is_test_class(node):
                names += [
                    f"{node.name}::{item.name}"
                    for item in node.body
                    if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)
                    and item.name.startswith("test")
                ]
        expanded = expand_inherited(source, "", [f"::{name}" for name in names])
        return [nodeid.removeprefix("::") for nodeid in expanded]

    def function_spans(self, source: str) -> list[FunctionSpan]:
        return function_spans(source)

    def inert_signature_lines(self, old: str, new: str, lines: set[int]) -> set[int]:
        return inert_signature_lines(old, new, lines)

    def docstring_lines(self, source: str) -> set[int]:
        return docstring_lines(source)

    def read_docstring_lines(self, config: Config) -> Callable[[str], set[int]]:
        everything = kept(("reads-docstrings", str(config.root)), lambda: _reads_docstrings(config))
        return lambda source: docstring_lines(source, read_only=not everything)

    def analyze(self, config: Config, *, cache: bool = True) -> PythonAnalysis:
        return PythonAnalysis(self, config, cache=cache)

    def run_with_coverage(
        self,
        config: Config,
        tests: Sequence[str] = (),
        *,
        runner: str | None = None,
        args: Sequence[str] = (),
        timeout: float | None = None,
        cancel: threading.Event | None = None,
    ) -> CoverageRun:
        return run_pytest(
            config,
            tests,
            python=runner or sys.executable,
            pytest_args=args,
            timeout=timeout,
            cancel=cancel,
        )

    def read_coverage(self, run: CoverageRun, config: Config) -> CoverageSnapshot:
        return read_coverage_data(
            run.data_file,
            config.root,
            run.results,
            config.outside_paths,
            Layout.of(config),
            # Read only: saving it would drop what this run did not look at.
            ImportCache(config.store_path / "imports.json").parse,
        )

    def runs_whole_suite(self, args: Sequence[str]) -> bool:
        return pytest_runs_whole_suite(args)

    def is_rule_file(self, path: str) -> bool:
        return rules.is_rule_file(path)

    def full_suite_reasons(
        self,
        changes: Iterable[ChangedFile],
        contents: ContentPair | None = None,
        *,
        installs_checked: bool = False,
    ) -> list[str]:
        return rules.full_suite_reasons(changes, contents, installs_checked=installs_checked)

    def scopes(self, changes: Iterable[ChangedFile]) -> dict[PurePosixPath, str]:
        return rules.conftest_scopes(changes)


def _helper_names(files: Iterable[PurePosixPath]) -> dict[str, set[PurePosixPath]]:
    """The test helpers by every name an import can give them.

    pytest puts the folder of each test file on ``sys.path``, or the folder
    above its packages: ``tests/api/fakes.py`` is ``fakes``, ``api.fakes`` or
    ``tests.api.fakes``.
    """
    names: dict[str, set[PurePosixPath]] = {}
    for file in files:
        if file.name == CONFTEST or discovery.is_test_file(file):
            continue
        parts = file.parent.parts if file.name == "__init__.py" else file.with_suffix("").parts
        for start in range(len(parts)):
            names.setdefault(".".join(parts[start:]), set()).add(file)
    return names


class PythonAnalysis(Analysis):
    """The import graph from ``ast``, plus the analyses that follow Python names."""

    def __init__(self, language: PythonLanguage, config: Config, *, cache: bool = True) -> None:
        self.language = language
        self.config = config
        discovery.use_test_files(config.test_files)
        self._cache = ImportCache(config.store_path / "imports.json") if cache else None
        self._outlines = OutlineCache(config.store_path / OUTLINES) if cache else None
        self.parse: Parser = self._cache.parse if self._cache is not None else parse_file
        self._graph: DependencyGraph | None = None
        self._reaching: tuple[frozenset[str] | None, set[str]] = (None, set())
        self._lines_read: dict[str, set[int]] = {}  # those reading a name changed on import
        self._helpers: dict[str, set[PurePosixPath]] | None = None
        self._direct: dict[PurePosixPath, tuple[set[str], set[PurePosixPath]]] = {}
        self._loaded: dict[PurePosixPath, set[str]] = {}

    @property
    def graph(self) -> DependencyGraph:
        if self._graph is None:
            root = self.config.root
            modules = discovery.discover_modules(root, self.config.source_paths)
            self._graph = DependencyGraph.build(root, modules, self.parse)
        return self._graph

    def reach_of_test_file(self, test_file: PurePosixPath) -> set[str]:
        return self.graph.reachable_from(self._imported_by(test_file))

    def reach_into(self, test_file: PurePosixPath, modules: set[str]) -> set[str]:
        if not modules:
            return set()
        key = frozenset(modules)
        if self._reaching[0] != key:
            # Modules whose import runs one of these: a test file importing
            # none of them cannot reach any, and needs no walk of the graph.
            self._reaching = (key, self.graph.reaching(modules))
        direct = self._imported_by(test_file)
        if not direct & self._reaching[1]:
            return set()
        if len(modules) == 1:
            return set(modules)
        return self.graph.reachable_from(direct) & modules

    def _imported_by(self, test_file: PurePosixPath) -> set[str]:
        """The project modules a test file loads: itself, or through the test code it uses.

        That is the ``conftest.py`` and ``__init__.py`` files of its folders,
        the helper modules any of them imports, and the helpers of those.
        """
        loaded = self._loaded.get(test_file)
        if loaded is not None:
            return loaded
        root = self.config.root
        pending = [test_file]
        for folder in test_file.parents:
            pending += [
                folder / name
                for name in (CONFTEST, "__init__.py")
                if (root / folder / name).is_file()
            ]
        modules: set[str] = set()
        seen = set(pending)
        while pending:
            direct, helpers = self._imports_of(pending.pop())
            modules |= direct
            pending += helpers - seen
            seen |= helpers
        self._loaded[test_file] = modules
        return modules

    def _imports_of(self, file: PurePosixPath) -> tuple[set[str], set[PurePosixPath]]:
        """The project modules and the test helpers a file of the test code imports."""
        known = self._direct.get(file)
        if known is not None:
            return known
        if self._helpers is None:
            self._helpers = _helper_names(python_files(self.config.root, self.config.test_paths))
        package = file.name == "__init__.py"
        parts = file.parent.parts if package else file.with_suffix("").parts
        current = ".".join(parts)
        modules: set[str] = set()
        helpers: set[PurePosixPath] = set()
        for statement in self.parse(self.config.root / file):
            modules |= resolve_import(statement, current, self.graph.modules, is_package=package)
            base = absolute_module(statement, current, is_package=package)
            if base is None or statement.type_checking:
                continue
            for name in (base, *(f"{base}.{name}" for name in statement.names)):
                helpers |= self._helpers.get(name, set())
        self._direct[file] = modules, helpers
        return modules, helpers

    def save(self) -> None:
        if self._cache is not None:
            self._cache.save()
        if self._outlines is not None:
            self._outlines.save()

    def trace_releases(
        self, store: CoverageMap, line_changes: Sequence[FileLineChanges]
    ) -> dict[str, list[str]]:
        """Tests that can tell a new release number from the old one.

        A file where nothing else changed is done with: its changed lines go.
        """
        root = self.config.root
        changed: dict[str, dict[str, str]] = {}
        done = []
        for change in line_changes:
            path = change.old_path
            if path is None or path != change.new_path or not path.endswith(".py"):
                continue
            module = self.language.module_for_path(path, self.config)
            before = store.baseline_text(path) if change.old_lines else None
            if module not in self.graph.modules or before is None:
                continue
            numbers = new_release(before, _read_file(root / path) or "")
            if numbers:
                changed[module] = numbers
                done.append(change)
        if not changed:
            return {}
        tracer = ReleaseTracer(
            graph=self.graph,
            store=store,
            read_source=self._reader_at_map(store),
            read_current=lambda path: _read_file(root / path),
            test_files=python_files(root, self.config.test_paths),
            outlines=self._outlines,
        )
        try:
            traced = tracer.trace_release(changed)
        except Untraceable:
            return {}  # like any other change
        for change in done:
            change.old_lines.clear()
            change.new_lines.clear()
        return traced.tests

    def _reader_at_map(self, store: CoverageMap) -> Callable[[str], str | None]:
        """Reads a file as it was when the map was made."""
        root, hashes = self.config.root, store.file_hashes()

        def read(path: str) -> str | None:
            file = root / path
            if file.is_file() and hashes.get(path) == file_sha(file):
                return _read_file(file)
            return store.baseline_text(path)

        return read

    def trace_fallbacks(
        self,
        store: CoverageMap,
        line_changes: Sequence[FileLineChanges],
        fallback: dict[str, str],
        signatures: Collection[str] = (),
    ) -> dict[str, list[str]]:
        """Follow import-time changes by the names they rebind, not by whole files.

        A file stays with the import graph when its change cannot be followed
        by name; the reason says why.
        """
        pending = {path for path, why in fallback.items() if why.startswith(IMPORT_TIME)}
        pending |= set(signatures) - fallback.keys()
        if not pending:
            return {}
        config = self.config
        root = config.root
        tracer = self._tracer(store)
        by_path = {change.old_path: change for change in line_changes if change.old_path}
        selected: dict[str, list[str]] = {}
        for path in sorted(pending):
            change = by_path.get(path)
            module = self.language.module_for_path(path, config)
            old_source = tracer.read_source(path)
            if change is None or module is None or old_source is None:
                continue
            new_source = _read_file(root / change.new_path) if change.new_path else None
            new = (new_source, set(change.new_lines)) if new_source is not None else None
            try:
                traced = tracer.trace(path, module, (old_source, set(change.old_lines)), new)
            except Untraceable as exc:
                if path in fallback:  # else its callers were found all the same
                    fallback[path] += f"; not followed by name: {exc}"
                continue
            fallback.pop(path, None)
            for file, lines in traced.lines.items():
                self._lines_read.setdefault(file, set()).update(lines)
            for nodeid, reasons in traced.tests.items():
                kept = selected.setdefault(nodeid, [])
                kept.extend(reason for reason in reasons if reason not in kept)
        return selected

    def _tracer(self, store: CoverageMap) -> ImportTimeTracer:
        root = self.config.root
        return ImportTimeTracer(
            graph=self.graph,
            store=store,
            read_source=self._reader_at_map(store),
            read_current=lambda path: _read_file(root / path),
            test_files=python_files(root, self.config.test_paths),
            outlines=self._outlines,
        )

    def tests_reading_lines(
        self, store: CoverageMap, path: str, lines: set[int], names: Collection[str]
    ) -> list[str] | None:
        module = self.language.module_for_path(path, self.config)
        source = store.baseline_text(path)
        if module not in self.graph.modules or source is None:
            return None
        # As if the names were others: who can tell is who reads what is made of them.
        text = source.splitlines(keepends=True)
        for number in lines:
            for name in names:
                text[number - 1] = text[number - 1].replace(name, f"{name[:-1]}_{name[-1]}")
        try:
            traced = self._tracer(store).trace(
                path, module, (source, lines), ("".join(text), lines)
            )
        except Untraceable:
            return None
        return sorted(traced.tests)

    def trace_state_writes(
        self, store: CoverageMap, line_changes: Sequence[FileLineChanges]
    ) -> dict[str, list[str]]:
        """Tests that read module state a changed function modifies in place.

        Such a test can see the change without calling the function: another
        test, or a fixture, calls it first and leaves the state behind.
        """
        config = self.config
        root = config.root
        writes: dict[str, tuple[str, set[str]]] = {}
        for change in line_changes:
            path = change.new_path
            if path is None or not path.endswith(".py") or not change.new_lines:
                continue
            try:
                source = (root / path).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            names = state_writes(source, change.new_lines)
            module = self.language.module_for_path(path, config) if names else None
            if module is not None:
                writes[path] = (module, names)
        if not writes:
            return {}

        def read_current(path: str) -> str | None:
            return _read_file(root / path)

        tracer = ImportTimeTracer(
            graph=self.graph,
            store=store,
            read_source=read_current,
            read_current=read_current,
            test_files=python_files(root, config.test_paths),
            outlines=self._outlines,
        )
        selected: dict[str, list[str]] = {}
        for path, (module, names) in sorted(writes.items()):
            shown = ", ".join(sorted(names))
            for nodeid in tracer.trace_names(module, names).tests:
                selected.setdefault(nodeid, []).append(
                    f"reads {shown} of {path}, which a changed function modifies"
                )
        return selected

    def trace_kept_values(
        self,
        store: CoverageMap,
        lines: Mapping[str, set[int]],
        readers: Collection[str],
        starters: Collection[str],
        chosen: Collection[str],
        finders: Collection[str] = (),
    ) -> dict[str, str]:
        kept_values = KeptValues(
            store=store,
            graph=lambda: self.graph,
            modules=discovery.discover_modules(self.config.root, self.config.source_paths),
            test_files=python_files(self.config.root, self.config.test_paths),
            root=self.config.root,
            outlines=self._outlines or OutlineCache(None),
        )
        return kept_values.trace(lines, self._lines_read, readers, starters, chosen, finders)

    def function_body_lines(self, source: str) -> set[int] | None:
        try:
            tree = parse(source)
        except SyntaxError:
            return None
        lines: set[int] = set()
        for node in definitions(tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                first = node.body[0]
                # The docstring or first statement on, so the def line and decorators stay out.
                lines.update(range(first.lineno, (node.end_lineno or first.lineno) + 1))
        return lines

    def loads_differently(self, before: str, after: str, *, alone: bool = False) -> bool:
        try:
            old, new = parse(before), parse(after)
        except SyntaxError:
            return True
        gone = _deleted_functions(old, after) if alone else set[ast.stmt]()
        return import_time_code(old, gone) != import_time_code(new)

    def tests_holding(self, test_file: str, source: str, lines: set[int]) -> list[str]:
        return tests_containing(source, test_file, lines)

    def tests_reached(
        self,
        test_file: str,
        source: str,
        lines: set[int],
        before: tuple[str, set[int]] | None,
    ) -> list[str] | None:
        return changed_tests(source, test_file, lines, before)

    def helper_dependents(
        self,
        changes: Sequence[ChangedFile],
        line_changes: Sequence[FileLineChanges] = (),
        read_before: Callable[[str], str | None] | None = None,
    ) -> tuple[dict[str, str], dict[PurePosixPath, str]]:
        """Test files and ``conftest.py`` directories that import a changed test helper."""
        test_dirs = [PurePosixPath(p) for p in self.config.test_paths]
        helpers = {
            PurePosixPath(change.path)
            for change in changes
            if change.path.endswith(".py")
            and any(PurePosixPath(change.path).is_relative_to(d) for d in test_dirs)
            and not discovery.is_test_file(PurePosixPath(change.path))
            and PurePosixPath(change.path).name != CONFTEST
        }
        if not helpers:
            return {}, {}
        root = self.config.root

        def read(path: str) -> str | None:
            try:
                return (root / path).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                return None

        files = python_files(root, self.config.test_paths)
        importers, conftest_dirs = helper_importers(files, read, helpers)
        shown = ", ".join(sorted(str(h) for h in helpers))
        test_files = {str(test_file): f"imports {shown}, which changed" for test_file in importers}
        scopes = {
            directory: f"{directory / CONFTEST} (imports {shown})" for directory in conftest_dirs
        }
        return test_files, scopes
