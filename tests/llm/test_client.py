import json

import httpx
import pytest

from impacta.llm.client import (
    AnthropicClient,
    LLMError,
    OpenAICompatibleClient,
    StaticClient,
    make_client,
)


def _transport(
    captured: list[httpx.Request], status: int, payload: dict[str, object]
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(status, json=payload)

    return httpx.MockTransport(handler)


def test_openai_compatible_request_and_response() -> None:
    captured: list[httpx.Request] = []
    payload = {
        "choices": [{"message": {"content": '{"extra_tests": []}'}}],
        "usage": {"prompt_tokens": 120, "completion_tokens": 8},
    }
    client = OpenAICompatibleClient(
        "gpt-test", "sk-1", "https://example.test/v1", transport=_transport(captured, 200, payload)
    )
    completion = client.complete("system text", "user text", max_tokens=50)
    assert completion.text == '{"extra_tests": []}'
    assert (completion.input_tokens, completion.output_tokens) == (120, 8)
    (request,) = captured
    assert request.url == "https://example.test/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer sk-1"
    body = json.loads(request.content)
    assert body["messages"][0] == {"role": "system", "content": "system text"}
    assert body["max_tokens"] == 50
    assert body["temperature"] == 0


def test_anthropic_request_and_response() -> None:
    captured: list[httpx.Request] = []
    payload = {
        "content": [{"type": "text", "text": "hello"}],
        "usage": {"input_tokens": 30, "output_tokens": 2},
    }
    client = AnthropicClient(
        "model-x", "key", "https://example.test", transport=_transport(captured, 200, payload)
    )
    completion = client.complete("sys", "prompt")
    assert completion.text == "hello"
    assert completion.input_tokens == 30
    (request,) = captured
    assert request.url.path == "/v1/messages"
    assert request.headers["x-api-key"] == "key"
    assert json.loads(request.content)["system"] == "sys"


def test_http_errors_become_llm_errors() -> None:
    client = OpenAICompatibleClient(
        "m", "k", "https://example.test", transport=_transport([], 429, {"error": "rate limited"})
    )
    with pytest.raises(LLMError, match="429"):
        client.complete("s", "p")


def test_malformed_responses_are_reported() -> None:
    client = OpenAICompatibleClient(
        "m", "k", "https://example.test", transport=_transport([], 200, {"nope": True})
    )
    with pytest.raises(LLMError, match="unexpected response"):
        client.complete("s", "p")


def test_network_failures_are_reported() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)

    client = OpenAICompatibleClient(
        "m", "k", "https://example.test", transport=httpx.MockTransport(handler)
    )
    with pytest.raises(LLMError, match="failed"):
        client.complete("s", "p")


def test_make_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "from-env")
    client = make_client("openrouter", "some/model")
    assert isinstance(client, OpenAICompatibleClient)
    assert client.model == "some/model"
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(LLMError, match="OPENAI_API_KEY"):
        make_client("openai", "m")
    with pytest.raises(LLMError, match="unknown provider"):
        make_client("nope", "m", api_key="k")


def test_static_client_replays_answers() -> None:
    client = StaticClient(["first", "second"])
    assert client.complete("s", "a").text == "first"
    assert client.complete("s", "b").text == "second"
    assert client.complete("s", "c").text == "second"
    assert client.prompts[0] == ("s", "a")
