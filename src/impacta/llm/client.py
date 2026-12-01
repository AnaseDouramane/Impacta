"""Talk to a language model through a small, provider-agnostic interface."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    import httpx

DEFAULT_TIMEOUT = 30.0


class LLMError(RuntimeError):
    """Raised when the model cannot be reached or answers with an error."""


@dataclass(frozen=True)
class Completion:
    """A model's answer and what it cost to get it."""

    text: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    cached: bool = False


class LLMClient(Protocol):
    """Anything that can turn a system prompt and a user prompt into text."""

    model: str

    def complete(self, system: str, prompt: str, *, max_tokens: int = 1024) -> Completion: ...


class _HTTPClient:
    """Shared plumbing: an ``httpx`` client, timing and error handling."""

    def __init__(
        self,
        model: str,
        api_key: str,
        base_url: str,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        import httpx

        self.model = model
        self._api_key = api_key
        self._http = httpx.Client(base_url=base_url, timeout=timeout, transport=transport)

    def complete(self, system: str, prompt: str, *, max_tokens: int = 1024) -> Completion:
        raise NotImplementedError

    def _post(self, path: str, headers: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
        import httpx

        try:
            response = self._http.post(path, headers=headers, json=body)
        except httpx.HTTPError as exc:
            raise LLMError(f"request to {self.model} failed: {exc}") from exc
        if response.status_code >= 400:
            raise LLMError(f"{self.model} returned {response.status_code}: {response.text[:300]}")
        data: dict[str, Any] = response.json()
        return data


class OpenAICompatibleClient(_HTTPClient):
    """Chat Completions API, as served by OpenAI, OpenRouter, Groq and others."""

    def complete(self, system: str, prompt: str, *, max_tokens: int = 1024) -> Completion:
        started = time.perf_counter()
        data = self._post(
            "/chat/completions",
            {"Authorization": f"Bearer {self._api_key}"},
            {
                "model": self.model,
                "max_tokens": max_tokens,
                "temperature": 0,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ],
            },
        )
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"unexpected response from {self.model}: {data}") from exc
        usage = data.get("usage") or {}
        return Completion(
            text=text,
            model=self.model,
            input_tokens=int(usage.get("prompt_tokens", 0)),
            output_tokens=int(usage.get("completion_tokens", 0)),
            seconds=time.perf_counter() - started,
        )


class AnthropicClient(_HTTPClient):
    """The Anthropic Messages API."""

    def complete(self, system: str, prompt: str, *, max_tokens: int = 1024) -> Completion:
        started = time.perf_counter()
        data = self._post(
            "/v1/messages",
            {"x-api-key": self._api_key, "anthropic-version": "2023-06-01"},
            {
                "model": self.model,
                "max_tokens": max_tokens,
                "temperature": 0,
                "system": system,
                "messages": [{"role": "user", "content": prompt}],
            },
        )
        try:
            text = "".join(
                block.get("text", "") for block in data["content"] if block.get("type") == "text"
            )
        except (KeyError, TypeError) as exc:
            raise LLMError(f"unexpected response from {self.model}: {data}") from exc
        usage = data.get("usage") or {}
        return Completion(
            text=text,
            model=self.model,
            input_tokens=int(usage.get("input_tokens", 0)),
            output_tokens=int(usage.get("output_tokens", 0)),
            seconds=time.perf_counter() - started,
        )


class StaticClient:
    """Returns fixed answers. For tests, evals and offline demos."""

    def __init__(self, answer: str | list[str], model: str = "static") -> None:
        self.model = model
        self._answers = [answer] if isinstance(answer, str) else list(answer)
        self.prompts: list[tuple[str, str]] = []

    def complete(self, system: str, prompt: str, *, max_tokens: int = 1024) -> Completion:
        self.prompts.append((system, prompt))
        text = self._answers[min(len(self.prompts), len(self._answers)) - 1]
        return Completion(text=text, model=self.model)


PROVIDERS: dict[str, tuple[type[_HTTPClient], str, str]] = {
    # name: (client class, base url, environment variable holding the key)
    "openai": (OpenAICompatibleClient, "https://api.openai.com/v1", "OPENAI_API_KEY"),
    "openrouter": (OpenAICompatibleClient, "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "groq": (OpenAICompatibleClient, "https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "anthropic": (AnthropicClient, "https://api.anthropic.com", "ANTHROPIC_API_KEY"),
}


def make_client(
    provider: str,
    model: str,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    transport: httpx.BaseTransport | None = None,
) -> LLMClient:
    """Build a client for a known provider; the key defaults to its usual variable."""
    try:
        cls, default_url, key_variable = PROVIDERS[provider]
    except KeyError as exc:
        known = ", ".join(sorted(PROVIDERS))
        raise LLMError(f"unknown provider {provider!r}; use one of: {known}") from exc
    key = api_key or os.environ.get(key_variable)
    if not key:
        raise LLMError(f"no API key: set {key_variable}")
    return cls(model, key, base_url or default_url, timeout=timeout, transport=transport)
