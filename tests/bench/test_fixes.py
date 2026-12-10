from pathlib import Path

import pytest

from helpers import GitRepo
from impacta_bench.env import RepoEnv, prepare
from impacta_bench.fixes import FIX_WORDS, fix_commits
from impacta_bench.manifest import RepoSpec
from impacta_bench.orchestrate import read_records, run_repo
from impacta_bench.runner import build_parent_map, ground_truth, run_suite

FIXED = "def double(n: int) -> int:\n    return n * 2\n"
BUGGY = "def double(n: int) -> int:\n    return n + 2\n"


@pytest.fixture
def fixed_env(tiny_project: GitRepo, tmp_path_factory: pytest.TempPathFactory) -> RepoEnv:
    """The tiny project, then a bug and the commit that fixes it with a test."""
    ops = tiny_project.root / "src" / "calc" / "ops.py"
    base = ops.read_text(encoding="utf-8")
    tiny_project.write("src/calc/ops.py", base + "\n\n" + BUGGY)
    tiny_project.commit("add double")
    tiny_project.write("src/calc/ops.py", base + "\n\n" + FIXED)
    tiny_project.write(
        "tests/test_double.py",
        "from calc.ops import double\n\n\ndef test_double() -> None:\n    assert double(3) == 6\n",
    )
    tiny_project.commit("Fix double for odd numbers")
    spec = RepoSpec(
        name="calc", url=str(tiny_project.root), ref=tiny_project.git("rev-parse", "HEAD")
    )
    return prepare(spec, tmp_path_factory.mktemp("work"))


def test_fix_words() -> None:
    assert FIX_WORDS.search("Fix crash on empty input")
    assert FIX_WORDS.search("handle the regression in 2.1")
    assert FIX_WORDS.search("fixes #123")
    assert not FIX_WORDS.search("add a prefix option")
    assert not FIX_WORDS.search("name the sum")


def test_only_fixes_that_change_tests_are_replayed(fixed_env: RepoEnv) -> None:
    (fix,) = fix_commits(fixed_env.root, fixed_env.spec)
    assert fix.commit.subject == "Fix double for odd numbers"
    assert fix.commit.source_files == ("src/calc/ops.py",)
    assert fix.test_files == ("tests/test_double.py",)
    assert fix.lines == 2
    replay = fix.replay()
    assert replay.sha == replay.parent == fix.commit.sha


def test_undoing_a_fix_brings_the_bug_back(fixed_env: RepoEnv) -> None:
    (fix,) = fix_commits(fixed_env.root, fixed_env.spec)
    commit = fix.replay()
    build = build_parent_map(fixed_env, commit)
    assert build.tests == 4
    baseline = run_suite(fixed_env)
    reversion = fix.reversion()
    truth = ground_truth(fixed_env, commit, reversion, baseline.failing, baseline=baseline)
    assert truth.status == "killed"
    assert truth.killers == {"tests/test_double.py::test_double"}
    ops = (fixed_env.root / "src" / "calc" / "ops.py").read_text(encoding="utf-8")
    assert ops.endswith(BUGGY)
    assert reversion.id == f"revert:{fix.commit.sha[:12]}"


def test_run_repo_replays_fixes_and_resumes(fixed_env: RepoEnv, tmp_path: Path) -> None:
    results = tmp_path / "results"
    results.mkdir()
    work_dir = fixed_env.root.parent.parent

    def run() -> Path:
        return run_repo(
            fixed_env.spec, work_dir, results, 0, 0, seed=0, log=lambda _: None, fixes=2
        )

    path = run()
    records = list(read_records(path))
    (record,) = [r for r in records if r["type"] == "mutant"]
    assert record["origin"] == "fix"
    assert record["status"] == "killed"
    assert record["fix"]["tests"] == ["tests/test_double.py"]
    impacta = next(s for s in record["selections"] if s["strategy"] == "impacta")
    assert impacta["caught"]
    assert impacta["first_failure_seconds"] is not None
    assert run() == path
    assert list(read_records(path)) == records
