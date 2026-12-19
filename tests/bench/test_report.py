from pathlib import Path
from typing import Any

import pytest

from impacta_bench.report import (
    group_table,
    render_markdown,
    strategy_table,
    tools_table,
    write_report,
)


def _strategy(name: str, safety: float, ratio: float) -> dict[str, Any]:
    return {
        "strategy": name,
        "mutants": 10,
        "caught": int(safety * 10),
        "safety": safety,
        "mean_selection_ratio": ratio,
        "median_selection_ratio": ratio / 2,
        "mean_time_ratio": ratio,
        "full_suite_rate": 0.1,
    }


SECTION = {
    "commits": 3,
    "mutants": 12,
    "killed": 10,
    "survived": 2,
    "timeout": 0,
    "suite_tests": 500,
    "strategies": [
        _strategy("impacta", 1.0, 0.12),
        _strategy("run-all", 1.0, 1.0),
        _strategy("random", 0.4, 0.12),
    ],
}
SUMMARY = {
    "generated_at": "2026-11-29T20:00:00+00:00",
    "impacta_version": "0.0.1",
    "python": "3.13.0",
    "overall": SECTION,
    "kinds": {"application": SECTION, "library": {**SECTION, "killed": 0}},
    "sizes": {"multi-line": SECTION, "single-line": SECTION},
    "repos": {
        "click": {**SECTION, "ref": "08b803cf32ce" + "0" * 28, "kind": "library"},
        "empty": {**SECTION, "killed": 0},
    },
}


def test_strategy_table_orders_and_formats() -> None:
    table = strategy_table(SECTION).splitlines()
    assert table[2].startswith("| Impacta | 10/10 (100.0%) | 12.0% | 6.0%")
    assert table[3].startswith("| Random, same size as Impacta | 4/10 (40.0%)")
    assert table[4].startswith("| Run everything |")


def test_markdown_mentions_every_repo() -> None:
    text = render_markdown(SUMMARY, ["tradeoff.png"])
    assert "### click" in text
    assert "`08b803cf32ce`" in text
    assert "No usable mutants" in text
    assert "![tradeoff](tradeoff.png)" in text


def test_write_report_draws_charts(tmp_path: Path) -> None:
    pytest.importorskip("matplotlib")
    path = write_report(SUMMARY, tmp_path)
    assert path.read_text().startswith("# Impacta benchmark results")
    assert (tmp_path / "tradeoff.png").stat().st_size > 1000


def test_group_table_skips_groups_without_detected_bugs() -> None:
    table = group_table(SUMMARY["kinds"], "Kind").splitlines()
    assert table[0].startswith("| Kind | Detected bugs |")
    assert table[2] == "| application | 10 | 10/10 | 12.0% / 6.0% | - | 4/10 | - |"
    assert len(table) == 3


def test_markdown_breaks_results_down() -> None:
    text = render_markdown(SUMMARY, [])
    assert "## Libraries and applications" in text
    assert "## Single-line and multi-line changes" in text
    assert "Library, pinned at `08b803cf32ce`" in text


def test_tools_table_compares_impacta_with_other_tools() -> None:
    section = {
        **SECTION,
        "strategies": [
            *SECTION["strategies"],
            _strategy("testmon", 0.9, 0.08),
            _strategy("picked", 0.2, 0.03),
        ],
    }
    table = tools_table({"click": section, "empty": {**section, "killed": 0}}).splitlines()
    assert table[0] == (
        "| Repository | Impacta caught | tests run | pytest-testmon caught | tests run "
        "| pytest-picked caught | tests run |"
    )
    assert table[2] == "| click | 10/10 | 12.0% | 9/10 | 8.0% | 2/10 | 3.0% |"
    assert len(table) == 3
    summary = {**SUMMARY, "overall": section}
    assert "## Compared with other tools" in render_markdown(summary, [])
    assert "## Compared with other tools" not in render_markdown(SUMMARY, [])


def test_held_out_report_shows_intervals_and_real_fixes() -> None:
    impacta = {
        **_strategy("impacta", 1.0, 0.12),
        "miss_rate_ci": (0.0, 0.2775),
        "mean_selection_ci": (0.08, 0.17),
        "median_first_failure_ratio": 0.03,
    }
    section = {**SECTION, "strategies": [impacta]}
    summary = {
        **SUMMARY,
        "overall": section,
        "set": "held-out",
        "impacta_commit": "0123456789abcdef" * 3,
        "origins": {"injected": section, "real fix undone": section},
    }
    text = render_markdown(summary, [])
    assert "Held-out repositories" in text
    assert "code at `0123456789ab`" in text
    assert "| Impacta | 0 | 0.0% to 27.8% | 12.0% (8.0% to 17.0%) | 3.0% |" in text
    assert "| real fix undone |" in text


def test_a_tool_that_could_not_run_is_shown_as_such() -> None:
    strategies = [
        _strategy("impacta", 1.0, 0.1),
        {**_strategy("testmon", 0.0, 0.0), "errors": 10},
        _strategy("picked", 0.5, 0.05),
    ]
    table = tools_table({"jinja": {**SECTION, "strategies": strategies}})
    assert "| jinja | 10/10 | 10.0% | could not run | - | 5/10 | 5.0% |" in table


def test_report_names_test_side_bugs_and_older_maps() -> None:
    summary = {**SUMMARY, "scopes": ["tests"], "map_ages": [10]}
    text = render_markdown(summary, [])
    assert "**Bugs in test code.**" in text
    assert "recorded 10 commits before the base" in text
