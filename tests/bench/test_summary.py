import json
from pathlib import Path

from impacta_bench.cli import main
from impacta_bench.summary import build_summary


def _record(repo: str, commit: str, status: str, caught: bool) -> dict[str, object]:
    return {
        "type": "mutant",
        "repo": repo,
        "commit": commit,
        "status": status,
        "mutant": {"size": 3 if not caught else 1},
        "map": {"tests": 40, "files": 3, "seconds": 1.0},
        "selections": [
            {
                "strategy": "impacta",
                "caught": caught,
                "selected_tests": 4,
                "total_tests": 40,
                "selected_seconds": 0.4,
                "total_seconds": 4.0,
                "full_suite": False,
            }
        ],
    }


def _write(results: Path) -> None:
    lines = [
        _record("click", "c1", "killed", True),
        _record("click", "c1", "killed", False),
        _record("click", "c2", "survived", False),
        {"type": "commit-done", "commit": "c1"},
    ]
    (results / "click.jsonl").write_text("\n".join(json.dumps(line) for line in lines) + "\n")


def test_build_summary(tmp_path: Path) -> None:
    _write(tmp_path)
    summary = build_summary(tmp_path)
    click = summary["repos"]["click"]
    assert click["commits"] == 2
    assert click["mutants"] == 3
    assert click["killed"] == 2
    assert click["survived"] == 1
    assert click["ref"]
    (impacta,) = click["strategies"]
    assert impacta["safety"] == 0.5
    assert impacta["mean_selection_ratio"] == 0.1
    assert summary["overall"]["mutants"] == 3
    assert click["kind"] == "library"
    assert summary["kinds"]["library"]["mutants"] == 3
    assert summary["sizes"]["single-line"]["mutants"] == 1
    assert summary["sizes"]["multi-line"]["mutants"] == 2


def test_report_command_writes_summary(tmp_path: Path) -> None:
    results = tmp_path / "results"
    results.mkdir()
    _write(results)
    assert main(["--work-dir", str(tmp_path / "w"), "--results-dir", str(results), "report"]) == 0
    assert json.loads((results / "summary.json").read_text())["overall"]["killed"] == 2


def test_summary_separates_real_fixes_and_names_the_code(tmp_path: Path) -> None:
    _write(tmp_path)
    fix = {**_record("click", "f1", "killed", True), "origin": "fix"}
    fix["mutant"] = {"size": 12}
    with (tmp_path / "click.jsonl").open("a") as handle:
        handle.write(json.dumps(fix) + "\n")
    summary = build_summary(tmp_path)
    assert summary["origins"]["real fix undone"]["killed"] == 1
    assert summary["origins"]["injected"]["killed"] == 2
    # A fix's size is lines changed, not mutated lines: it stays out of the size groups.
    assert sum(group["mutants"] for group in summary["sizes"].values()) == 3
    assert summary["set"] == "development"
    assert summary["impacta_commit"] is None or len(summary["impacta_commit"]) >= 40
