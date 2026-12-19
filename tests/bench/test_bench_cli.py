from pathlib import Path

import pytest

from impacta_bench.cli import build_parser, main


def test_parser_defaults() -> None:
    args = build_parser().parse_args(["run"])
    assert args.commits == 8
    assert args.mutants == 3
    assert args.repo is None


def test_main_creates_directories(tmp_path: Path) -> None:
    pytest.importorskip("matplotlib")  # the report draws charts
    work, results = tmp_path / "work", tmp_path / "results"
    assert main(["--work-dir", str(work), "--results-dir", str(results), "report"]) == 0
    assert (results / "summary.json").is_file()
    assert work.is_dir()
    assert results.is_dir()
