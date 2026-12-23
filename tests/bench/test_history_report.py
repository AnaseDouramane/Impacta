"""The history benchmark's summary, and the scale test's generated project."""

import json
from pathlib import Path

from impacta_bench.history_report import render, repo_summary
from impacta_bench.stress import generate


def _write(path: Path, records: list[dict]) -> None:
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


def test_the_summary_counts_misses_mutants_and_time(tmp_path: Path) -> None:
    update = {
        "type": "update",
        "impacta": {"select_seconds": 0.5, "run_seconds": 1.5, "missed": []},
        "testmon": {"ok": True, "seconds": 3.0, "missed": ["t::b"]},
        "full": {"seconds": 20.0, "tests": 100},
        "broke": ["t::a", "t::b"],
        "fixed": [],
    }
    mutant = {
        "type": "mutant",
        "status": "killed",
        "impacta": {"caught": True, "selected_tests": 5, "total_tests": 100},
        "testmon": {"caught": False, "selected_tests": 10, "total_tests": 100},
    }
    _write(tmp_path / "proj.jsonl", [{"type": "start"}, update, update, mutant])
    summary = repo_summary(tmp_path / "proj.jsonl")
    assert summary["commits"] == 2
    assert summary["outcome_changes"] == 4
    assert (summary["impacta_missed"], summary["testmon_missed"]) == (0, 2)
    assert summary["mutants"] == {"impacta": (1, 1), "testmon": (0, 1)}
    assert summary["seconds"] == {"full": 40.0, "impacta": 4.0, "testmon": 6.0}
    report = render(tmp_path)
    assert "| proj | 100 | 2 | 4 | 0 / 2 | 1/1 / 0/1 | 5.0% / 10.0% | 40 s / 4 s / 6 s |" in report
    assert "10.0x faster" in report


def test_the_generated_project_has_the_tests_asked_for(tmp_path: Path) -> None:
    generate(tmp_path, 1200)
    tests = sum(
        text.count("def test_")
        for text in (p.read_text() for p in (tmp_path / "tests").glob("*.py"))
    )
    assert tests == 1200
    assert len(list((tmp_path / "src/big").glob("m*.py"))) == 12


def test_the_summary_says_when_the_map_was_not_kept_up(tmp_path: Path) -> None:
    def update(action: str) -> dict:
        return {
            "type": "update",
            "impacta": {"select_seconds": 0, "run_seconds": 0, "missed": [], "action": action},
            "testmon": {"ok": True, "seconds": 1.0, "missed": []},
            "full": {"seconds": 1.0, "tests": 1},
            "broke": [],
            "fixed": [],
        }

    _write(tmp_path / "good.jsonl", [update("updated")])
    _write(tmp_path / "proj.jsonl", [update("updated"), update("kept"), {"type": "skipped"}])
    report = render(tmp_path)
    assert "proj: Impacta did not update its map at 1 of 2 commits" in report
    assert "proj: 1 commits left out" in report
    assert "good:" not in report
