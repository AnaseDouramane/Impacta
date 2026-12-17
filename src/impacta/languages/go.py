"""Go modules, tested with ``go test``.

The unit of the import graph is the package (a directory); a test id is the
test file and the top-level test function, ``store/cache_test.go::TestEvict``.

Per-test coverage comes from compiling each package's tests once with
coverage of the whole module (``go test -c -cover -coverpkg=./...``) and
running the binary once per test with ``-test.run '^Name$'``, each run
writing its own profile. A run of the same binary with no test records what
package initialisation executes (``init`` functions), which every test runs.

Go's coverage instruments function bodies only. Package-level declarations
(imports, constants, variables, types) and multi-line signatures are recorded
as code that runs when the package loads, so a change to them falls back to
the import graph, or, for a signature, to the tests that run the function.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from impacta.config import Config
from impacta.coverage_select import FunctionSpan, SourceReader
from impacta.discovery import Module
from impacta.git import ChangedFile, FileLineChanges
from impacta.graph import DependencyGraph
from impacta.languages import Analysis, ContentPair, Language
from impacta.results import CoverageRun, CoverageRunError, TestResult
from impacta.store import CoverageSnapshot, Lines, unpacked

HELPER_SOURCE = Path(__file__).parent / "go_helper" / "main.go"
GO_MOD = "go.mod"
RULE_FILES = {"go.mod", "go.sum", "go.work", "go.work.sum"}
# Changes to these can change what every test builds against.
FULL_SUITE_FILES = {"go.mod": "dependencies or the Go version", "go.work": "the workspace"}
_SKIPPED_DIRS = {"vendor", "testdata"}
_RESULT = re.compile(r"^\s*--- (PASS|FAIL|SKIP): (\S+) \((\d+(?:\.\d+)?)s\)", re.MULTILINE)
_PROFILE_LINE = re.compile(r"^(.+):(\d+)\.\d+,(\d+)\.\d+ \d+ (\d+)$")
_NARROWING = {"-test.run", "-test.skip", "-test.short", "-test.list", "-test.failfast"}
_SNAPSHOT = "snapshot.json"
_OUTPUT_KEPT = 4000  # characters of a failing test's output kept as its message


class GoError(RuntimeError):
    """Raised when the go command is missing or the helper cannot be built."""


@dataclass(frozen=True)
class GoFile:
    """What the helper reports about one Go file."""

    package: str
    imports: tuple[str, ...]
    funcs: tuple[dict[str, Any], ...]
    decls: tuple[tuple[int, int], ...]

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> GoFile:
        return cls(
            package=data.get("package", ""),
            imports=tuple(data.get("imports") or ()),
            funcs=tuple(data.get("funcs") or ()),
            decls=tuple((int(a), int(b)) for a, b in data.get("decls") or ()),
        )

    @property
    def tests(self) -> list[str]:
        return [f["name"] for f in self.funcs if f.get("test")]

    def test_spans(self) -> dict[str, range]:
        """Each test function's lines, from ``func`` to its closing brace."""
        return {
            f["name"]: range(f["signature"][0], f["body"][1] + 1)
            for f in self.funcs
            if f.get("test")
        }

    def load_time_lines(self) -> set[int]:
        """Lines outside function bodies that hold code: declarations and signatures."""
        lines: set[int] = set()
        for start, end in self.decls:
            lines.update(range(start, end + 1))
        for func in self.funcs:
            lines.update(range(func["signature"][0], func["signature"][1] + 1))
        return lines


@dataclass(frozen=True)
class GoModule:
    path: str  # the module path from go.mod
    files: dict[str, GoFile]  # relative path -> file

    def package_of(self, file: str) -> str:
        """The import path of the package in ``file``'s directory."""
        directory = PurePosixPath(file).parent
        return self.path if str(directory) == "." else f"{self.path}/{directory}"


class GoLanguage(Language):
    """Go, with ``go test`` and its coverage instrumentation."""

    name = "go"
    default_source_paths = (".",)
    default_test_paths = (".",)

    def __init__(self) -> None:
        self._helper: Path | None = None
        self._lock = threading.Lock()

    # Files and modules -----------------------------------------------------

    def source_files(self, root: Path, directories: Iterable[str]) -> list[PurePosixPath]:
        found: set[PurePosixPath] = set()
        for directory in directories:
            base = (root / directory).resolve()
            if not base.is_dir():
                continue
            for current, dirs, files in os.walk(base):
                dirs[:] = sorted(
                    d
                    for d in dirs
                    if d not in _SKIPPED_DIRS
                    and not d.startswith((".", "_"))
                    and not (Path(current) / d / GO_MOD).is_file()
                )
                for name in files:
                    if name.endswith(".go") and not name.startswith((".", "_")):
                        path = Path(current, name).relative_to(root.resolve())
                        found.add(PurePosixPath(path.as_posix()))
        return sorted(found)

    def test_files(self, root: Path, test_paths: Iterable[str]) -> list[PurePosixPath]:
        return [p for p in self.source_files(root, test_paths) if self.is_test_file(p)]

    def is_test_file(self, path: PurePosixPath) -> bool:
        return path.name.endswith("_test.go")

    def module_for_path(self, path: str, config: Config) -> str | None:
        file = PurePosixPath(path)
        if file.suffix != ".go" or self.is_test_file(file):
            return None
        if not any(_under(file, directory) for directory in config.source_paths):
            return None
        module = module_path(config.root)
        if module is None:
            return None
        directory = str(file.parent)
        return module if directory == "." else f"{module}/{directory}"

    def tests_in_file(self, source: str) -> list[str]:
        return self.parse_source(source, "tests_test.go").tests

    def function_spans(self, source: str) -> list[FunctionSpan]:
        spans = []
        for func in self.parse_source(source).funcs:
            signature = range(func["signature"][0], func["signature"][1] + 1)
            body = range(func["body"][0], func["body"][1] + 1)
            spans.append(FunctionSpan(func["name"], frozenset(signature), frozenset(body)))
        return spans

    # The helper ------------------------------------------------------------

    def helper(self) -> Path:
        """The helper binary, built once from its source with the local go command."""
        with self._lock:
            if self._helper is not None and self._helper.is_file():
                return self._helper
            source = HELPER_SOURCE.read_bytes()
            digest = hashlib.sha256(source).hexdigest()[:16]
            cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
            binary = cache / "impacta" / f"impacta-go-{digest}{_exe()}"
            if not binary.is_file():
                binary.parent.mkdir(parents=True, exist_ok=True)
                partial = binary.with_name(f"{binary.name}.{os.getpid()}.tmp")
                result = _go(
                    ["build", "-o", str(partial), str(HELPER_SOURCE)],
                    cwd=HELPER_SOURCE.parent,
                    env={"GOWORK": "off", "GOFLAGS": ""},
                )
                if result.returncode != 0:
                    raise GoError(f"could not build the Go helper:\n{result.stdout}")
                partial.replace(binary)
            self._helper = binary
            return binary

    def read_module(self, root: Path) -> GoModule:
        result = subprocess.run(
            [str(self.helper()), "module", str(root)],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise GoError(f"could not read the Go module at {root}:\n{result.stderr}")
        data = json.loads(result.stdout)
        files = {path: GoFile.from_json(info) for path, info in data["files"].items()}
        return GoModule(data.get("path") or "", files)

    def parse_source(self, source: str, name: str = "source.go") -> GoFile:
        """Parse ``source`` as a file called ``name``: only ``_test.go`` files hold tests."""
        result = subprocess.run(
            [str(self.helper()), "file", PurePosixPath(name).name],
            input=source,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            return GoFile("", (), (), ())
        return GoFile.from_json(json.loads(result.stdout))

    # Static analysis -------------------------------------------------------

    def analyze(self, config: Config, *, cache: bool = True) -> GoAnalysis:
        return GoAnalysis(self, config)

    # Running tests ---------------------------------------------------------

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
        go = runner or "go"
        if shutil.which(go) is None:
            raise CoverageRunError(f"{go} was not found; install Go or pass --runner")
        module = self.read_module(config.root)
        if not module.path:
            raise CoverageRunError(f"no module directive in {config.root / GO_MOD}")
        plan = _plan(module, self.test_files(config.root, config.test_paths), tests)
        data_dir = config.store_path / "go-coverage"
        shutil.rmtree(data_dir, ignore_errors=True)
        data_dir.mkdir(parents=True)
        deadline = time.monotonic() + timeout if timeout else None
        run = _Run(config.root, module, go, list(args), data_dir, deadline, cancel)
        with ThreadPoolExecutor(max_workers=max(1, min(len(plan), os.cpu_count() or 1))) as pool:
            for _ in pool.map(run.package, sorted(plan.items())):
                pass
        if run.stopped:
            raise CoverageRunError(run.stopped)
        snapshot = run.snapshot()
        (data_dir / _SNAPSHOT).write_text(
            json.dumps(
                {
                    "by_test": {
                        t: {f: sorted(unpacked(lines)) for f, lines in files.items()}
                        for t, files in snapshot.by_test.items()
                    },
                    "import_time": {
                        f: sorted(unpacked(lines)) for f, lines in snapshot.import_time.items()
                    },
                }
            ),
            encoding="utf-8",
        )
        failed = any(r.outcome == "failed" for r in run.results.values())
        return CoverageRun(data_dir, 1 if failed else 0, "\n".join(run.output), run.results)

    def read_coverage(self, run: CoverageRun, config: Config) -> CoverageSnapshot:
        data = json.loads((run.data_file / _SNAPSHOT).read_text(encoding="utf-8"))
        return CoverageSnapshot(
            by_test={
                t: {f: set(lines) for f, lines in files.items()}
                for t, files in data["by_test"].items()
            },
            import_time={f: set(lines) for f, lines in data["import_time"].items()},
        )

    def runs_whole_suite(self, args: Sequence[str]) -> bool:
        return not any(arg.split("=", 1)[0] in _NARROWING for arg in args)

    # Rules -----------------------------------------------------------------

    def is_rule_file(self, path: str) -> bool:
        return PurePosixPath(path).name in RULE_FILES

    def full_suite_reasons(
        self,
        changes: Iterable[ChangedFile],
        contents: ContentPair | None = None,
        *,
        installs_checked: bool = False,
    ) -> list[str]:
        reasons = []
        for change in changes:
            what = FULL_SUITE_FILES.get(PurePosixPath(change.path).name)
            if what is not None:
                reasons.append(f"{change.path} changed: {what} can affect every test")
        return reasons


class GoAnalysis(Analysis):
    """Packages and their imports, as the helper reads them from the source."""

    language: GoLanguage

    def __init__(self, language: GoLanguage, config: Config) -> None:
        self.language = language
        self.config = config
        self._module: GoModule | None = None
        self._graph: DependencyGraph | None = None

    @property
    def module(self) -> GoModule:
        if self._module is None:
            self._module = self.language.read_module(self.config.root)
        return self._module

    @property
    def graph(self) -> DependencyGraph:
        if self._graph is None:
            module = self.module
            packages: dict[str, Module] = {}
            imports: dict[str, set[str]] = {}
            for path, file in module.files.items():
                if self.language.module_for_path(path, self.config) is None:
                    continue
                name = module.package_of(path)
                # A package is a directory; its first file stands for it where a path is needed.
                packages.setdefault(name, Module(name, PurePosixPath(path)))
                imports.setdefault(name, set()).update(file.imports)
            self._graph = DependencyGraph.from_edges(packages, imports)
        return self._graph

    def reach_of_test_file(self, test_file: PurePosixPath) -> set[str]:
        file = self.module.files.get(str(test_file))
        own = self.module.package_of(str(test_file))
        direct = {own, *(file.imports if file else ())}
        return self.graph.reachable_from(direct)

    def tests_reached(
        self,
        test_file: str,
        source: str,
        lines: set[int],
        before: tuple[str, set[int]] | None,
    ) -> list[str] | None:
        """The tests whose functions hold every changed line, or None if some line is outside.

        Without ``before`` the deleted lines cannot be seen, so the whole file runs.
        """
        if before is None:
            return None
        parsed = self.language.parse_source(source, test_file)
        reached = _tests_holding(parsed, lines)
        if reached is None:
            return None
        old_source, old_lines = before
        earlier = _tests_holding(self.language.parse_source(old_source, test_file), old_lines)
        if earlier is None:
            return None
        # A test that was removed has nothing left to run.
        reached |= earlier & set(parsed.tests)
        return [f"{test_file}::{name}" for name in sorted(reached)]

    def helper_dependents(
        self,
        changes: Sequence[ChangedFile],
        line_changes: Sequence[FileLineChanges] = (),
        read_before: SourceReader | None = None,
    ) -> tuple[dict[str, str], dict[PurePosixPath, str]]:
        """Test files of the same package as a test file whose shared code changed.

        Every test file of a package compiles together, so a helper, a
        variable or ``TestMain`` in one can affect the tests in all of them.
        An edit that stays inside test functions, before and after, shares
        nothing; anything else, or an edit Impacta cannot see line by line,
        selects the package's other test files.
        """
        by_path = {c.new_path: c for c in line_changes if c.new_path}
        root = self.config.root
        test_files = self.language.test_files(root, self.config.test_paths)
        selected: dict[str, str] = {}
        for change in changes:
            file = PurePosixPath(change.path)
            if not self.language.is_test_file(file):
                continue
            if self._only_inside_tests(change, by_path.get(change.path), read_before):
                continue
            for other in test_files:
                if other.parent == file.parent and other != file:
                    reason = f"shares its package with {change.path}, whose shared code changed"
                    selected.setdefault(str(other), reason)
        return selected, {}

    def _only_inside_tests(
        self,
        change: ChangedFile,
        lines: FileLineChanges | None,
        read_before: SourceReader | None,
    ) -> bool:
        if change.status != "modified" or lines is None or lines.old_path is None:
            return False
        try:
            source = (self.config.root / change.path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return False
        now = self.language.parse_source(source, change.path)
        if _tests_holding(now, set(lines.new_lines)) is None:
            return False
        if not lines.old_lines:
            return True
        old_source = read_before(lines.old_path) if read_before else None
        if old_source is None:
            return False
        old = self.language.parse_source(old_source, lines.old_path)
        return _tests_holding(old, set(lines.old_lines)) is not None


def _tests_holding(parsed: GoFile, lines: set[int]) -> set[str] | None:
    """Tests whose functions hold all of ``lines``, or None when a line is outside every test."""
    spans = parsed.test_spans()
    reached: set[str] = set()
    for line in lines:
        holders = [name for name, span in spans.items() if line in span]
        if not holders:
            return None
        reached.update(holders)
    return reached


def _plan(
    module: GoModule, test_files: Sequence[PurePosixPath], requested: Sequence[str]
) -> dict[str, dict[str, list[str]]]:
    """Package directory -> test file -> test names to run."""
    known = {str(f): module.files[str(f)].tests for f in test_files if str(f) in module.files}
    wanted: dict[str, list[str] | None] = {}
    if not requested:
        wanted = dict.fromkeys(known)
    for nodeid in requested:
        file, _, name = nodeid.partition("::")
        if file not in known:
            continue
        if not name:
            wanted[file] = None
        elif wanted.get(file, []) is not None:
            wanted.setdefault(file, []).append(name.split("::", 1)[0])  # type: ignore[union-attr]
    plan: dict[str, dict[str, list[str]]] = {}
    for file, names in wanted.items():
        tests = known[file] if names is None else [n for n in known[file] if n in names]
        if tests:
            directory = str(PurePosixPath(file).parent)
            plan.setdefault(directory, {})[file] = tests
    return plan


class _Run:
    """One run of the selected tests, package by package."""

    def __init__(
        self,
        root: Path,
        module: GoModule,
        go: str,
        args: list[str],
        data_dir: Path,
        deadline: float | None,
        cancel: threading.Event | None,
    ) -> None:
        self.root = root
        self.module = module
        self.go = go
        self.args = args
        self.data_dir = data_dir
        self.deadline = deadline
        self.cancel = cancel
        self.lock = threading.Lock()
        self.results: dict[str, TestResult] = {}
        self.by_test: dict[str, dict[str, set[int]]] = {}
        self.init_lines: dict[str, set[int]] = {}
        self.output: list[str] = []
        self.stopped = ""

    def package(self, item: tuple[str, dict[str, list[str]]]) -> None:
        directory, files = item
        stem = hashlib.sha256(directory.encode()).hexdigest()[:12]
        binary = self.data_dir / f"{stem}.test{_exe()}"
        target = "." if directory == "." else f"./{directory}"
        build = _go(
            [
                "test",
                "-c",
                "-cover",
                "-covermode=set",
                "-coverpkg=./...",
                "-o",
                str(binary),
                target,
            ],
            cwd=self.root,
            go=self.go,
            timeout=self._remaining(),
        )
        if build.returncode != 0 or not binary.is_file():
            message = build.stdout[-_OUTPUT_KEPT:]
            with self.lock:
                self.output.append(
                    f"FAIL\t{self.module.package_of(directory + '/x.go')}"
                    f" [build failed]\n{build.stdout.rstrip()}"
                )
                for file, names in files.items():
                    for name in names:
                        self.results[f"{file}::{name}"] = TestResult("failed", 0.0, message)
            return
        workdir = self.root / directory
        init_profile = self.data_dir / f"{stem}.init.out"
        self._execute(binary, workdir, "^$", init_profile)
        init = self._read_profile(init_profile)
        with self.lock:
            for file, lines in init.items():
                self.init_lines.setdefault(file, set()).update(lines)
        failures: list[str] = []
        counts = {"passed": 0, "failed": 0, "skipped": 0}
        for file, names in files.items():
            for name in names:
                if self._should_stop():
                    return
                nodeid = f"{file}::{name}"
                profile = self.data_dir / f"{stem}.{name}.out"
                started = time.monotonic()
                result = self._execute(binary, workdir, f"^{name}$", profile)
                elapsed = time.monotonic() - started
                if result is None:
                    return
                outcome, duration = _outcome(result, name, elapsed)
                message = result.stdout[-_OUTPUT_KEPT:] if outcome == "failed" else ""
                covered = {
                    f: lines - init.get(f, set())
                    for f, lines in self._read_profile(profile).items()
                }
                counts[outcome] += 1
                if outcome == "failed":
                    failures.append(result.stdout.rstrip())
                with self.lock:
                    self.results[nodeid] = TestResult(outcome, duration, message)
                    self.by_test[nodeid] = {f: lines for f, lines in covered.items() if lines}
        summary = ", ".join(f"{n} {outcome}" for outcome, n in counts.items() if n)
        status = "FAIL" if failures else "ok  "
        package = self.module.package_of(f"{directory}/x.go")
        with self.lock:
            self.output.append("\n".join([*failures, f"{status}\t{package}\t{summary}"]))

    def _execute(
        self, binary: Path, workdir: Path, pattern: str, profile: Path
    ) -> subprocess.CompletedProcess[str] | None:
        command = [
            str(binary),
            f"-test.run={pattern}",
            "-test.v",
            "-test.count=1",
            f"-test.coverprofile={profile}",
            *self.args,
        ]
        try:
            return subprocess.run(
                command,
                cwd=workdir,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=self._remaining(),
                check=False,
            )
        except subprocess.TimeoutExpired:
            with self.lock:
                self.stopped = "the tests timed out"
            return None

    def _read_profile(self, profile: Path) -> dict[str, set[int]]:
        """Executed lines by file, relative to the root, for files in this module."""
        covered: dict[str, set[int]] = {}
        try:
            text = profile.read_text(encoding="utf-8")
        except OSError:
            return covered
        prefix = f"{self.module.path}/"
        for line in text.splitlines()[1:]:
            match = _PROFILE_LINE.match(line)
            if match is None or match.group(4) == "0":
                continue
            name, start, end = match.group(1), int(match.group(2)), int(match.group(3))
            if not name.startswith(prefix):
                continue
            covered.setdefault(name[len(prefix) :], set()).update(range(start, end + 1))
        return covered

    def _remaining(self) -> float | None:
        if self.deadline is None:
            return None
        return max(0.1, self.deadline - time.monotonic())

    def _should_stop(self) -> bool:
        if self.cancel is not None and self.cancel.is_set():
            with self.lock:
                self.stopped = "the run was cancelled"
        if self.deadline is not None and time.monotonic() > self.deadline:
            with self.lock:
                self.stopped = "the tests timed out"
        return bool(self.stopped)

    def snapshot(self) -> CoverageSnapshot:
        """The run's coverage, with what loads with each package kept apart from the tests."""
        import_time = {file: set(lines) for file, lines in self.init_lines.items()}
        for path, file in self.module.files.items():
            if path.endswith("_test.go"):
                continue
            lines = file.load_time_lines()
            if lines:
                import_time.setdefault(path, set()).update(lines)
        by_test: dict[str, dict[str, Lines]] = {
            nodeid: dict(files.items()) for nodeid, files in self.by_test.items()
        }
        loaded: dict[str, Lines] = dict(import_time.items())
        return CoverageSnapshot(by_test=by_test, import_time=loaded)


def _outcome(
    result: subprocess.CompletedProcess[str], name: str, elapsed: float
) -> tuple[str, float]:
    for status, test, seconds in _RESULT.findall(result.stdout):
        if test == name:
            outcome = {"PASS": "passed", "FAIL": "failed", "SKIP": "skipped"}[status]
            return outcome, float(seconds)
    # No result line: the binary crashed (a panic in another goroutine, os.Exit).
    return ("passed" if result.returncode == 0 else "failed"), elapsed


def module_path(root: Path) -> str | None:
    """The module path declared in ``root/go.mod``."""
    try:
        text = (root / GO_MOD).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    for line in text.splitlines():
        fields = line.split("//", 1)[0].split()
        if len(fields) >= 2 and fields[0] == "module":
            return fields[1].strip('"`')
    return None


def _under(file: PurePosixPath, directory: str) -> bool:
    return directory in ("", ".") or file.is_relative_to(directory)


def _exe() -> str:
    return ".exe" if os.name == "nt" else ""


def _go(
    arguments: list[str],
    *,
    cwd: Path,
    go: str = "go",
    env: dict[str, str] | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run the go command, merging its output streams."""
    if shutil.which(go) is None:
        raise GoError(f"{go} was not found: Impacta needs Go installed for Go projects")
    try:
        return subprocess.run(
            [go, *arguments],
            cwd=cwd,
            env={**os.environ, **(env or {})},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise CoverageRunError("the tests timed out while building") from exc
