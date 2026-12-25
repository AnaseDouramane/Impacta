"""Impacta in a run that pytest-cov, or coverage.py, measures too."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from impacta import touches
from impacta.config import load_config
from impacta.recorder import available
from impacta.store import CoverageMap

pytest.importorskip("pytest_cov")
both_measure = pytest.mark.skipif(
    not available(), reason="before Python 3.12 one process has room for one measurement"
)

PYPROJECT = """
[project]
name = "shop"
version = "0"

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["src"]

[tool.coverage.run]
source = ["src"]
"""
CHILDREN = 'patch = ["subprocess"]\nparallel = true\n'
FILES = {
    "src/shop/__init__.py": "",
    "src/shop/price.py": "def price(n):\n    if n > 5:\n        return n\n    return n * 2\n",
    "src/shop/cli.py": "import sys\nfrom shop.price import price\nprint(price(int(sys.argv[1])))\n",
    # Starts another process, after putting the project's configuration of coverage.py
    # back in place, as pytest-cov's own hook does up to its version 6.
    "src/shop/outer.py": """import os
import subprocess
import sys

import coverage

if "COVERAGE_PROCESS_CONFIG" in os.environ:
    os.environ["COVERAGE_PROCESS_CONFIG"] = coverage.Coverage().config.serialize()
subprocess.run([sys.executable, "-m", "shop.cli", "9"], check=True)
""",
    "tests/conftest.py": """import os
from pathlib import Path

os.environ["PYTHONPATH"] = str(Path(__file__).parents[1] / "src")
NAMES = ("COVERAGE_PROCESS_START", "COVERAGE_PROCESS_CONFIG", "IMPACTA_CONTEXT")


def pytest_sessionstart():
    global before
    before = [os.environ.get(name) for name in NAMES]


def pytest_sessionfinish():
    assert before == [os.environ.get(name) for name in NAMES]
""",
    "tests/test_price.py": """import subprocess
import sys

from shop.price import price


def test_here():
    assert price(1) == 2


def test_child():
    subprocess.run([sys.executable, "-m", "shop.cli", "2"], check=True)


def test_child_of_a_child():
    subprocess.run([sys.executable, "-m", "shop.outer"], check=True)


def test_none():
    assert True
""",
}


def _project(root: Path, *, coverage: str = "", addopts: str = "") -> Path:
    for name, text in FILES.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    text = PYPROJECT.replace("[tool.coverage", f'addopts = "{addopts}"\n\n[tool.coverage')
    (root / "pyproject.toml").write_text(text + coverage, encoding="utf-8")
    return root


def _run(root: Path, *command: str, tracer: bool = False) -> subprocess.CompletedProcess[str]:
    """Run a module; with ``tracer``, as on Python 3.11."""
    ours = ("IMPACTA_", "PYTEST_", "COVERAGE_", "COV_")
    env = {k: v for k, v in os.environ.items() if not k.startswith(ours)}
    if tracer:
        env["IMPACTA_COVERAGE_CORE"] = "ctrace"
    return subprocess.run(
        [sys.executable, "-m", *command],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def _pytest(root: Path, *args: str, tracer: bool = False) -> str:
    result = _run(root, "pytest", "-p", "no:cacheprovider", *args, tracer=tracer)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def _who_ran(root: Path, file: str = "src/shop/price.py") -> dict[str, set[int]]:
    with CoverageMap.open(load_config(root)) as store:
        found = store.tests_covering(file, set(range(1, 20)))
    return {nodeid.partition("::")[2]: lines for nodeid, lines in found.items()}


def _totals(output: str) -> list[list[str]]:
    lines = [line.split() for line in output.splitlines()]
    return [line for line in lines if line and line[-1].endswith("%") and "[" not in line]


def _edit(root: Path, old: str, new: str) -> None:
    path = root / "src/shop/price.py"
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


@both_measure
@pytest.mark.parametrize(
    "coverage",
    [
        pytest.param("", id="this process"),
        pytest.param(CHILDREN, id="children too"),
        pytest.param(
            CHILDREN.replace("]", ', "fork", "execv", "_exit"]') + "sigterm = true\n",
            id="every patch",
            marks=pytest.mark.skipif(os.name == "nt", reason="coverage.py has none on Windows"),
        ),
    ],
)
def test_the_map_and_the_report_are_those_of_each_alone(tmp_path: Path, coverage: str) -> None:
    alone = _project(tmp_path / "alone")
    _pytest(alone, "--impacta")
    expected = _who_ran(alone)
    assert set(expected) == {"test_here", "test_child", "test_child_of_a_child"}
    theirs = _pytest(_project(tmp_path / "theirs", coverage=coverage), "--cov")

    both = _project(tmp_path / "both", coverage=coverage)
    output = _pytest(both, "--impacta", "--cov")
    assert _who_ran(both) == expected
    assert _who_ran(both, "src/shop/cli.py") == _who_ran(alone, "src/shop/cli.py")
    assert _totals(output) == _totals(theirs) != []
    _edit(both, "return n\n", "return +n\n")
    assert "1 selected, 3 deselected" in _pytest(both, "--impacta", "--cov")


@both_measure
def test_children_are_recorded_beside_an_older_pytest_cov(tmp_path: Path) -> None:
    # Up to its version 6 its own hook measures them, told by this variable.
    alone = _project(tmp_path / "alone")
    _pytest(alone, "--impacta")
    both = _project(tmp_path / "both")
    with (both / "tests/conftest.py").open("a", encoding="utf-8") as conftest:
        conftest.write('\n\nos.environ["COV_CORE_DATAFILE"] = "elsewhere"\n')
    _pytest(both, "--impacta", "--cov")
    assert _who_ran(both) == _who_ran(alone)


@both_measure
def test_a_run_under_coverage_records_the_map(tmp_path: Path) -> None:
    root = _project(tmp_path)
    result = _run(root, "coverage", "run", "-m", "pytest", "--impacta")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "test_here" in _who_ran(root)
    assert _totals(_run(root, "coverage", "report").stdout)


@both_measure
def test_the_threshold_is_for_full_runs(tmp_path: Path) -> None:
    root = _project(tmp_path, addopts="--cov --cov-fail-under=20")
    assert "Required test coverage of 20% reached" in _pytest(root, "--impacta")

    nothing = _pytest(root, "--impacta")
    assert "0 selected, 4 deselected" in nothing
    assert _totals(nothing) == []  # nothing ran: there is nothing to report

    _edit(root, "return n\n", "return +n\n")
    some = _pytest(root, "--impacta")
    assert "1 selected, 3 deselected" in some
    assert "of the selected tests only; --cov-fail-under is for full runs" in some
    assert _totals(some)

    _edit(root, "return +n\n", "return n\n")
    selected = _run(root, "impacta", "run")
    assert selected.returncode == 0, selected.stdout + selected.stderr
    assert "--cov-fail-under is for full runs" in selected.stdout

    path = root / "pyproject.toml"
    path.write_text(path.read_text(encoding="utf-8").replace("=20", "=99"), encoding="utf-8")
    assert _run(root, "pytest", "--impacta-all").returncode == 1


def test_a_project_that_always_measures_records_with_no_cov(tmp_path: Path) -> None:
    root = _project(tmp_path, addopts="--cov")
    _pytest(root, "--impacta", "--no-cov", tracer=True)
    assert "test_here" in _who_ran(root)


def test_one_measurement_at_a_time_with_a_tracer(tmp_path: Path) -> None:
    root = _project(tmp_path, addopts="--cov")
    output = _pytest(root, "--impacta", tracer=True)
    assert "pytest-cov is measuring this run (add --no-cov to update the map)" in output
    assert _totals(output)
    assert not (root / ".impacta/map.sqlite").exists()

    # Here the map is what the run is for.
    built = _run(root, "impacta", "map", "build", tracer=True)
    assert built.returncode == 0, built.stdout + built.stderr
    assert set(_who_ran(root)) == {"test_here", "test_child", "test_child_of_a_child"}


def test_a_child_measured_for_someone_else_only_may_run_any_code(tmp_path: Path) -> None:
    ours = {touches.ENV_CONTEXT: "test", touches.COVERAGE_PROCESS_START: "/run/child-coverage.toml"}
    assert touches._is_measured(ours)
    assert not touches._is_measured({touches.COVERAGE_PROCESS_START: "/run/child-coverage.toml"})
    assert not touches._is_measured({**ours, touches.COVERAGE_PROCESS_START: "/home/.coveragerc"})
    # The packed configuration is the one coverage.py takes.
    for theirs in ("", "e30=", "not base64"):
        assert not touches._is_measured({**ours, touches.COVERAGE_PROCESS_CONFIG: theirs})


def test_a_configuration_impacta_cannot_read_is_left_alone() -> None:
    from impacta.coverage_plugin import _shared_config

    assert _shared_config(None, None, pytest_cov=False) is None
    assert _shared_config(None, "not a configuration", pytest_cov=False) == ""
