import asyncio
import json

import httpx
import pytest

from app.integrations.llm_provider import LLMAdapter, LLMError, LLMRequest
from app.integrations.openai_compatible import (
    OpenAICompatibleTransport,
    describe_configuration,
    validate_base_url,
)

BASE = "http://127.0.0.1:8000/v1"


def request() -> LLMRequest:
    return LLMRequest(
        model="org/local-model", instructions="Return JSON.", schema={"type": "object"},
        pages=(), prompt_version="p1", schema_version="s1", timeout_seconds=5,
        max_output_tokens=100, text_context="{}",
    )


def transport(handler: httpx.MockTransport, key: str | None = None) -> OpenAICompatibleTransport:
    return OpenAICompatibleTransport(BASE, key, client=httpx.AsyncClient(transport=handler))


def ok_body(content: str = '{"a":1}', finish: str = "stop") -> dict[str, object]:
    return {
        "model": "org/local-model",
        "choices": [{
            "finish_reason": finish,
            "message": {"role": "assistant", "content": content},
        }],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }


def test_success_sends_schema_and_no_auth_header_without_key() -> None:
    seen: dict[str, object] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["auth"] = req.headers.get("authorization")
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json=ok_body())

    reply = asyncio.run(transport(httpx.MockTransport(handler)).complete(request()))
    assert reply.text == '{"a":1}' and reply.usage.output_tokens == 5
    assert seen["url"] == f"{BASE}/chat/completions" and seen["auth"] is None
    body = seen["body"]
    assert isinstance(body, dict) and body["response_format"]["type"] == "json_schema"
    assert body["max_tokens"] == 100 and body["stream"] is False


def test_api_key_is_sent_only_when_configured() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.headers["authorization"] == "Bearer k"
        return httpx.Response(200, json=ok_body())

    asyncio.run(transport(httpx.MockTransport(handler), "k").complete(request()))


@pytest.mark.parametrize(("status", "code"), [
    (429, "RATE_LIMITED"), (504, "PROVIDER_TIMEOUT"), (503, "PROVIDER_UNAVAILABLE"),
])
def test_http_failures_map_to_stable_codes(status: int, code: str) -> None:
    t = transport(httpx.MockTransport(lambda _r: httpx.Response(status, text="secret body")))
    with pytest.raises(LLMError) as err:
        asyncio.run(t.complete(request()))
    assert err.value.code == code and "secret" not in str(err.value)


def test_timeout_and_connection_errors() -> None:
    def timeout(_r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("t")

    def down(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("c")

    with pytest.raises(LLMError) as a:
        asyncio.run(transport(httpx.MockTransport(timeout)).complete(request()))
    with pytest.raises(LLMError) as b:
        asyncio.run(transport(httpx.MockTransport(down)).complete(request()))
    assert (a.value.code, b.value.code) == ("PROVIDER_TIMEOUT", "PROVIDER_UNAVAILABLE")


@pytest.mark.parametrize("body", [
    {"choices": []}, {"choices": [{"finish_reason": "stop", "message": {}}]}, [], "x",
    {"choices": [{"finish_reason": "tool_calls", "message": {"content": "x"}}]},
])
def test_malformed_responses_rejected(body: object) -> None:
    t = transport(httpx.MockTransport(lambda _r: httpx.Response(200, json=body)))
    with pytest.raises(LLMError) as err:
        asyncio.run(t.complete(request()))
    assert err.value.code == "INVALID_OUTPUT"


def test_non_json_body_rejected() -> None:
    t = transport(httpx.MockTransport(lambda _r: httpx.Response(200, text="<html>")))
    with pytest.raises(LLMError) as err:
        asyncio.run(t.complete(request()))
    assert err.value.code == "INVALID_OUTPUT"


def test_length_finish_is_incomplete_via_adapter() -> None:
    body = ok_body(finish="length")
    t = transport(httpx.MockTransport(lambda _r: httpx.Response(200, json=body)))
    with pytest.raises(LLMError) as err:
        asyncio.run(LLMAdapter("openai_compatible", "org/local-model", t).complete(request()))
    assert err.value.code == "INCOMPLETE_OUTPUT"


@pytest.mark.parametrize("url", [
    "ftp://h/v1", "http://user:pw@h/v1", "http://h/v1?x=1", "http://h/v1#f", "", "http://",
])
def test_invalid_base_urls_rejected(url: str) -> None:
    with pytest.raises(ValueError):
        validate_base_url(url)


def test_configuration_summary_exposes_no_secret_host_or_model() -> None:
    summary = describe_configuration("OpenAI_Compatible", "org/secret-model", BASE, "sk-secret")
    text = json.dumps(summary)
    assert "sk-secret" not in text and "127.0.0.1" not in text and "secret-model" not in text
    assert summary == {
        "provider": "openai_compatible", "model_configured": True,
        "endpoint_configured": True, "credential_configured": True,
    }
