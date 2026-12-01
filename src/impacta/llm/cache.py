"""Remember model answers, so the same change never costs a second call."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from impacta.llm.client import Completion, LLMClient
from impacta.store import CoverageMap


def request_key(model: str, system: str, prompt: str) -> str:
    """Hash of everything that determines the answer: the model and both prompts.

    The prompt contains the diff of the changed files and the list of tests,
    so a new change or a new test gives a new key.
    """
    digest = hashlib.sha256()
    for part in (model, system, prompt):
        digest.update(part.encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


class CachedClient:
    """Wraps a client; answers are stored in the coverage map's database."""

    def __init__(self, client: LLMClient, store: CoverageMap) -> None:
        self.model = client.model
        self._client = client
        self._store = store

    def complete(self, system: str, prompt: str, *, max_tokens: int = 1024) -> Completion:
        key = request_key(self.model, system, prompt)
        row = self._store.connection.execute(
            "SELECT text, input_tokens, output_tokens FROM llm_cache WHERE key = ?", (key,)
        ).fetchone()
        if row is not None:
            return Completion(
                text=str(row[0]),
                model=self.model,
                input_tokens=int(row[1]),
                output_tokens=int(row[2]),
                cached=True,
            )
        completion = self._client.complete(system, prompt, max_tokens=max_tokens)
        with self._store.connection:
            self._store.connection.execute(
                "INSERT OR REPLACE INTO llm_cache "
                "(key, model, text, input_tokens, output_tokens, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    key,
                    self.model,
                    completion.text,
                    completion.input_tokens,
                    completion.output_tokens,
                    datetime.now(UTC).isoformat(timespec="seconds"),
                ),
            )
        return completion
