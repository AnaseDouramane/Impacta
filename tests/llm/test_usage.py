from pathlib import Path

import pytest

from helpers import GitRepo, sample_repo_with_map
from impacta.config import load_config
from impacta.engine import select
from impacta.llm.client import Completion, StaticClient
from impacta.llm.usage import MeteredClient, Prices, record_call, summarize_usage
from impacta.store import CoverageMap


def test_prices() -> None:
    prices = Prices(input_per_mtok=3.0, output_per_mtok=15.0)
    completion = Completion("x", "m", input_tokens=2000, output_tokens=100)
    assert prices.cost(completion) == pytest.approx(0.0075)
    cached = Completion("x", "m", input_tokens=2000, output_tokens=100, cached=True)
    assert prices.cost(cached) == 0.0


def test_summary(tmp_path: Path) -> None:
    with CoverageMap(tmp_path / "map.sqlite") as store:
        assert summarize_usage(store).calls == 0
        prices = Prices(1.0, 2.0)
        record_call(store, Completion("a", "m", 1000, 100, seconds=2.0), prices)
        record_call(store, Completion("a", "m", 1000, 100, seconds=4.0), prices)
        record_call(store, Completion("a", "m", 1000, 100, cached=True), prices)
        summary = summarize_usage(store)
    assert (summary.calls, summary.cached) == (3, 1)
    assert summary.input_tokens == 3000
    assert summary.cost == pytest.approx(0.0024)
    assert summary.mean_seconds == pytest.approx(3.0)


def test_unpriced_calls_have_unknown_cost(tmp_path: Path) -> None:
    with CoverageMap(tmp_path / "map.sqlite") as store:
        MeteredClient(StaticClient("x"), store).complete("s", "p")
        assert summarize_usage(store).cost is None


def test_engine_meters_calls(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    repo.write("src/shop/data/currencies.yaml", "EUR: 1\n")
    config = load_config(repo.root)
    selection = select(config, llm=StaticClient('{"extra_tests": []}'), llm_prices=Prices(1, 1))
    assert selection.llm is not None
    assert selection.llm["cost"] == 0.0
    with CoverageMap.open(config) as store:
        assert summarize_usage(store).calls == 1
