from pathlib import Path

import pytest

from helpers import GitRepo
from impacta_bench.env import RepoEnv, prepare
from impacta_bench.manifest import RepoSpec
from impacta_bench.mutation import DELETE, find_deletions, outside_tests
from impacta_bench.orchestrate import read_records, run_repo
from impacta_bench.runner import StaleMapError, build_parent_map, commit_mutants, map_commit
from impacta_bench.sampling import sample_commits

HELPERS = """\
import pytest

LIMIT = 3


@pytest.fixture
def value():
    v = 1
    v += 1
    return v


def helper():
    \"\"\"A docstring stays.\"\"\"
    return 2


def test_one(value):
    total = value
    assert total == 2


class TestGroup:
    def setup_method(self):
        self.n = 1
        self.n += 1

    def test_two(self):
        assert self.n == 2
"""


def test_outside_tests_keeps_fixtures_helpers_and_setup() -> None:
    lines = outside_tests(HELPERS)
    assert {3, 7, 8, 9, 10, 13, 14, 15, 23, 24, 25, 26} <= lines
    assert not {18, 19, 20, 28, 29} & lines


def test_deletions_keep_the_code_valid() -> None:
    deletions = find_deletions(HELPERS, "tests/test_x.py", outside_tests(HELPERS))
    # Imports and docstrings stay; so does a statement alone in its block.
    assert {m.line for m in deletions} == {3, 8, 9, 10, 15, 25, 26}
    assert all(m.operator == DELETE for m in deletions)
    mutated = next(m for m in deletions if m.line == 9).apply(HELPERS)
    assert "    v += 1\n" not in mutated
    assert mutated.count("\n") == HELPERS.count("\n") - 1
    compile(mutated, "x", "exec")


@pytest.fixture
def three_commits(tiny_project: GitRepo, tmp_path_factory: pytest.TempPathFactory) -> RepoEnv:
    tiny_project.write(
        "tests/conftest.py",
        "import pytest\n\n\n@pytest.fixture\ndef one():\n    x = 1\n    return x\n",
    )
    tiny_project.commit("add a fixture")
    ops = (tiny_project.root / "src/calc/ops.py").read_text()
    tiny_project.write("src/calc/ops.py", ops.replace("    return n > 0\n", "    return 0 < n\n"))
    tiny_project.commit("flip the comparison")
    spec = RepoSpec(
        name="calc", url=str(tiny_project.root), ref=tiny_project.git("rev-parse", "HEAD")
    )
    # Under a dot directory, as ~/.cache is for real runs.
    return prepare(spec, tmp_path_factory.mktemp(".work"))


def test_test_side_mutants_stay_out_of_the_tests(three_commits: RepoEnv) -> None:
    commits = sample_commits(three_commits.root, three_commits.spec, 5)
    commit = next(c for c in commits if c.subject == "flip the comparison")
    mutants = commit_mutants(three_commits, commit, 4, seed=0, scope="tests")
    # The only test code outside a test is the fixture in conftest.py.
    assert {m.path for m in mutants} == {"tests/conftest.py"}
    assert {m.line for m in mutants} <= {6, 7}


def test_an_older_map_is_recorded_further_back(three_commits: RepoEnv) -> None:
    commits = sample_commits(three_commits.root, three_commits.spec, 5)
    latest = next(c for c in commits if c.subject == "flip the comparison")
    older = map_commit(three_commits, latest, 2)
    assert older != latest.parent
    build = build_parent_map(three_commits, latest, 2)
    assert (build.commit, build.age) == (older, 2)
    with pytest.raises(StaleMapError):
        map_commit(three_commits, latest, 10)


def test_run_repo_with_an_older_map_and_test_side_mutants(
    three_commits: RepoEnv, tmp_path: Path
) -> None:
    results = tmp_path / "results"
    results.mkdir()
    work_dir = three_commits.root.parent.parent
    path = run_repo(
        three_commits.spec,
        work_dir,
        results,
        commits=3,
        mutants=2,
        seed=0,
        log=lambda _: None,
        scope="tests",
        map_age=1,
    )
    records = list(read_records(path))
    mutants = [r for r in records if r["type"] == "mutant"]
    assert mutants
    assert all(r["scope"] == "tests" and r["map"]["age"] == 1 for r in mutants)
    assert any(r["type"] == "commit-skipped" for r in records)  # the first commit has no history
    for record in mutants:
        if record["status"] == "killed":
            impacta = next(s for s in record["selections"] if s["strategy"] == "impacta")
            assert impacta["caught"]
