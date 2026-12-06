"""Opt-in OpenAI-compatible Chat Completions transport for self-hosted open-weight models.

Works with any server exposing ``POST {base_url}/chat/completions`` (vLLM, TGI, Ollama,
llama.cpp server, LM Studio ...) so a Hugging Face model can be served locally without
OpenAI credentials. No default endpoint, model or credential; no hidden retries.
"""

from __future__ import annotations

import base64
from urllib.parse import urlsplit

import httpx

from app.integrations.llm_provider import LLMError, LLMReply, LLMRequest, TokenUsage


def validate_base_url(base_url: str) -> str:
    """Return a normalized http(s) base URL, rejecting credentials/queries/fragments."""
    value = base_url.strip()
    parts = urlsplit(value)
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or any(ch in value for ch in "\r\n \t")
    ):
        raise ValueError("Invalid LLM_BASE_URL")
    return value.rstrip("/")


def _reply(value: object) -> LLMReply:
    if not isinstance(value, dict):
        raise LLMError("INVALID_OUTPUT")
    usage = value.get("usage")
    if usage is not None and not isinstance(usage, dict):
        raise LLMError("INVALID_OUTPUT")
    try:
        tokens = TokenUsage(
            usage.get("prompt_tokens") if usage else None,
            usage.get("completion_tokens") if usage else None,
        )
    except ValueError:
        raise LLMError("INVALID_OUTPUT") from None
    model = value.get("model")
    if model is not None and (not isinstance(model, str) or not model.strip()):
        raise LLMError("INVALID_OUTPUT")
    choices = value.get("choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        raise LLMError("INVALID_OUTPUT")
    choice = choices[0]
    message = choice.get("message")
    if not isinstance(message, dict):
        raise LLMError("INVALID_OUTPUT")
    finish = choice.get("finish_reason")
    if finish == "content_filter" or message.get("refusal"):
        return LLMReply(None, tokens, model, refused=True)
    if finish == "length":
        return LLMReply(None, tokens, model, incomplete=True)
    if finish != "stop" or message.get("tool_calls"):
        raise LLMError("INVALID_OUTPUT")
    content = message.get("content")
    if not isinstance(content, str):
        raise LLMError("INVALID_OUTPUT")
    return LLMReply(content, tokens, model)


class OpenAICompatibleTransport:
    def __init__(
        self,
        base_url: str,
        api_key: str | None = None,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = validate_base_url(base_url)
        key = (api_key or "").strip()
        if "\r" in key or "\n" in key:
            raise ValueError("Invalid LLM_API_KEY")
        self._api_key = key or None  # Local servers commonly need no credential.
        self._client = client

    async def complete(self, request: LLMRequest) -> LLMReply:
        if request.text_context is not None:
            user_content: str | list[dict[str, object]] = request.text_context
        else:
            user_content = [
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:{page.mime_type};base64,"
                        + base64.b64encode(page.content).decode("ascii")
                    },
                }
                for page in request.pages
            ]
        payload = {
            "model": request.model,
            "messages": [
                {"role": "system", "content": request.instructions},
                {"role": "user", "content": user_content},
            ],
            "max_tokens": request.max_output_tokens,
            "temperature": 0,
            "stream": False,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "investigator_decision"
                    if request.text_context is not None
                    else "invoice_extraction",
                    "strict": True,
                    "schema": request.schema,
                },
            },
        }
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        url = f"{self._base_url}/chat/completions"

        async def send(client: httpx.AsyncClient) -> httpx.Response:
            return await client.post(
                url, headers=headers, json=payload,
                timeout=request.timeout_seconds, follow_redirects=False,
            )

        try:
            if self._client is not None:
                response = await send(self._client)
            else:
                async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
                    response = await send(client)
        except httpx.TimeoutException:
            raise LLMError("PROVIDER_TIMEOUT") from None
        except httpx.HTTPError:
            raise LLMError("PROVIDER_UNAVAILABLE") from None
        if response.status_code == 429:
            raise LLMError("RATE_LIMITED")
        if response.status_code in (408, 504):
            raise LLMError("PROVIDER_TIMEOUT")
        if not response.is_success:
            raise LLMError("PROVIDER_UNAVAILABLE")
        try:
            return _reply(response.json())
        except ValueError:
            raise LLMError("INVALID_OUTPUT") from None


def describe_configuration(
    provider: str, model: str, base_url: str, api_key: str
) -> dict[str, object]:
    """Non-secret provider summary for health/readiness output (no host, key or model ID)."""
    try:
        endpoint_valid = bool(base_url.strip()) and bool(validate_base_url(base_url))
    except ValueError:
        endpoint_valid = False
    return {
        "provider": provider.strip().lower() or None,
        "model_configured": bool(model.strip()),
        "endpoint_configured": endpoint_valid,
        "credential_configured": bool(api_key.strip()),
    }
