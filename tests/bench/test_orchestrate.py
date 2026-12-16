from pathlib import Path

from impacta_bench.env import RepoEnv
from impacta_bench.orchestrate import read_records, run_many, run_repo


def test_run_repo_records_and_resumes(tiny_env: RepoEnv, tmp_path: Path) -> None:
    work_dir = tiny_env.root.parent.parent
    results = tmp_path / "results"
    results.mkdir()
    path = run_repo(
        tiny_env.spec, work_dir, results, commits=1, mutants=2, seed=0, log=lambda _: None
    )
    records = list(read_records(path))
    mutants = [r for r in records if r["type"] == "mutant"]
    assert len(mutants) == 2
    assert records[-1] == {"type": "commit-done", "commit": mutants[0]["commit"]}
    first = mutants[0]
    assert {s["strategy"] for s in first["selections"]} == {
        "impacta",
        "impacta-static",
        "filename",
        "random",
        "run-all",
        "testmon",
        "picked",
        "impacted",
        "incremental",
    }
    assert first["map"]["tests"] == 3
    assert first["testmon"]["ok"]

    # A second run finds everything done and adds nothing.
    run_repo(tiny_env.spec, work_dir, results, commits=1, mutants=2, seed=0, log=lambda _: None)
    assert list(read_records(path)) == records


def test_truncated_lines_are_ignored(tmp_path: Path) -> None:
    path = tmp_path / "r.jsonl"
    path.write_text('{"type": "commit-done", "commit": "a"}\n{"type": "mut')
    assert list(read_records(path)) == [{"type": "commit-done", "commit": "a"}]


def test_run_many_in_parallel(tiny_env: RepoEnv, tmp_path: Path) -> None:
    work_dir = tiny_env.root.parent.parent
    results = tmp_path / "results"
    results.mkdir()
    paths = run_many([tiny_env.spec], work_dir, results, commits=1, mutants=1, seed=0, jobs=2)
    assert paths == [results / "calc.jsonl"]


def test_commits_whose_tests_cannot_run_are_skipped(tiny_env: RepoEnv, tmp_path: Path) -> None:
    from dataclasses import replace

    spec = replace(tiny_env.spec, pytest_args=("--no-such-option",))
    results = tmp_path / "results"
    results.mkdir()
    path = run_repo(spec, tiny_env.root.parent.parent, results, 1, 1, 0, log=lambda _: None)
    (record,) = read_records(path)
    assert record["type"] == "commit-skipped"
    assert "pytest exited with code" in record["reason"]
