from pathlib import Path

from helpers import copy_sample_project
from impacta.config import load_config
from impacta.coverage import read_coverage_data, run_with_coverage
from impacta.store import CoverageMap
from impacta_bench.misses import CATEGORIES, diagnose, miss_table
from impacta_bench.report import miss_section


def _store(tmp_path: Path) -> CoverageMap:
    project = copy_sample_project(tmp_path / "sample")
    run = run_with_coverage(load_config(project))
    store = CoverageMap(tmp_path / "map.sqlite")
    store.replace_all(read_coverage_data(run.data_file, project), project, run.results)
    return store


def test_diagnose_categories(tmp_path: Path) -> None:
    store = _store(tmp_path)
    money = "src/shop/money.py"
    assert diagnose(store, money, ["tests/test_new.py::test_x"], False) == "unknown-test"
    assert diagnose(store, money, ["tests/test_strings.py::test_slugify"], False) == "file-not-run"
    assert (
        diagnose(store, money, ["tests/test_money.py::test_to_cents_rounds"], False)
        == "lines-not-run"
    )
    assert diagnose(store, money, ["tests/test_strings.py::test_slugify"], True) == "graph-gap"
    store.close()


def test_miss_table_and_section() -> None:
    records = [
        {"selections": [{"strategy": "impacta", "miss": "file-not-run"}]},
        {
            "selections": [
                {"strategy": "impacta", "miss": "file-not-run"},
                {"strategy": "impacta-static", "miss": "graph-gap"},
            ]
        },
        {"selections": [{"strategy": "impacta", "caught": True}]},
    ]
    assert miss_table(records) == [("file-not-run", 2)]
    assert miss_table(records, "impacta-static") == [("graph-gap", 1)]
    section = miss_section(miss_table(records))
    assert CATEGORIES["file-not-run"] in section[2]
    assert miss_section([])[0].startswith("Impacta missed no")
