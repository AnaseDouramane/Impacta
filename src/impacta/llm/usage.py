"""Record what each model call cost, in tokens, money and time."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from impacta.llm.client import Completion, LLMClient
from impacta.store import CoverageMap


@dataclass(frozen=True)
class Prices:
    """US dollars per million input and output tokens."""

    input_per_mtok: float
    output_per_mtok: float

    def cost(self, completion: Completion) -> float:
        if completion.cached:
            return 0.0
        return (
            completion.input_tokens * self.input_per_mtok
            + completion.output_tokens * self.output_per_mtok
        ) / 1_000_000


@dataclass(frozen=True)
class UsageSummary:
    calls: int
    cached: int
    input_tokens: int
    output_tokens: int
    cost: float | None  # None when no price was configured
    mean_seconds: float


class MeteredClient:
    """Wraps a client and logs every call to the store."""

    def __init__(self, client: LLMClient, store: CoverageMap, prices: Prices | None = None) -> None:
        self.model = client.model
        self._client = client
        self._store = store
        self._prices = prices

    def complete(self, system: str, prompt: str, *, max_tokens: int = 1024) -> Completion:
        completion = self._client.complete(system, prompt, max_tokens=max_tokens)
        record_call(self._store, completion, self._prices)
        return completion


def record_call(store: CoverageMap, completion: Completion, prices: Prices | None) -> None:
    with store.connection:
        store.connection.execute(
            "INSERT INTO llm_call "
            "(at, model, input_tokens, output_tokens, seconds, cached, cost) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                datetime.now(UTC).isoformat(timespec="seconds"),
                completion.model,
                completion.input_tokens,
                completion.output_tokens,
                completion.seconds,
                int(completion.cached),
                prices.cost(completion) if prices else None,
            ),
        )


def summarize_usage(store: CoverageMap) -> UsageSummary:
    row = store.connection.execute(
        "SELECT COUNT(*), COALESCE(SUM(cached), 0), COALESCE(SUM(input_tokens), 0), "
        "COALESCE(SUM(output_tokens), 0), SUM(cost), COUNT(cost), "
        "COALESCE(AVG(CASE WHEN cached = 0 THEN seconds END), 0) FROM llm_call"
    ).fetchone()
    calls, cached, input_tokens, output_tokens, cost, priced, mean_seconds = row
    return UsageSummary(
        calls=int(calls),
        cached=int(cached),
        input_tokens=int(input_tokens),
        output_tokens=int(output_tokens),
        cost=float(cost) if priced else None,
        mean_seconds=float(mean_seconds),
    )
