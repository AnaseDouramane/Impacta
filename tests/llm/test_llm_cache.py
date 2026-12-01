from pathlib import Path

from helpers import GitRepo, sample_repo_with_map
from impacta.config import load_config
from impacta.engine import select
from impacta.llm.cache import CachedClient, request_key
from impacta.llm.client import Completion, StaticClient
from impacta.store import CoverageMap


class CountingClient(StaticClient):
    def complete(self, system: str, prompt: str, *, max_tokens: int = 1024) -> Completion:
        result = super().complete(system, prompt, max_tokens=max_tokens)
        return Completion(text=result.text, model=self.model, input_tokens=100, output_tokens=10)


def test_request_key_depends_on_everything() -> None:
    base = request_key("m", "s", "p")
    assert base == request_key("m", "s", "p")
    assert (
        len(
            {
                base,
                request_key("m2", "s", "p"),
                request_key("m", "s2", "p"),
                request_key("m", "s", "p2"),
            }
        )
        == 4
    )
    assert request_key("ab", "c", "") != request_key("a", "bc", "")


def test_second_identical_request_is_served_from_cache(tmp_path: Path) -> None:
    client = CountingClient('{"extra_tests": []}')
    with CoverageMap(tmp_path / "map.sqlite") as store:
        cached = CachedClient(client, store)
        first = cached.complete("s", "p")
        second = cached.complete("s", "p")
        cached.complete("s", "different")
    assert not first.cached
    assert second.cached
    assert (second.text, second.input_tokens, second.output_tokens) == (first.text, 100, 10)
    assert len(client.prompts) == 2


def test_cache_survives_reopening(tmp_path: Path) -> None:
    with CoverageMap(tmp_path / "map.sqlite") as store:
        CachedClient(CountingClient("answer"), store).complete("s", "p")
    fresh = CountingClient("other")
    with CoverageMap(tmp_path / "map.sqlite") as store:
        assert CachedClient(fresh, store).complete("s", "p").text == "answer"
    assert fresh.prompts == []


def test_engine_reuses_cached_answers(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    repo.write("src/shop/data/currencies.yaml", "EUR: 1\n")
    client = StaticClient('{"extra_tests": [], "confidence": 0.9}')
    first = select(load_config(repo.root), llm=client)
    second = select(load_config(repo.root), llm=client)
    assert len(client.prompts) == 1
    assert first.llm is not None and second.llm is not None
    assert (first.llm["cached"], second.llm["cached"]) == (False, True)
