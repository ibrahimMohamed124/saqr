import asyncio
import json

import pytest

from app.integrations.llm_provider import (
    LLMAdapter,
    LLMError,
    LLMReply,
    LLMRequest,
    TokenUsage,
    VisionPage,
)
from app.services.extraction import ExtractionService


def page(index: int = 0) -> VisionPage:
    # Synthetic bytes, not decoded by this boundary; canonical storage owner validates images.
    return VisionPage(index, "image/png", b"synthetic page", 100, 200)


def raw_candidate() -> str:
    return json.dumps({
        "document_label": None,
        "supplier": {"name": None, "address": None, "trn": None},
        "buyer": {"name": None, "address": None, "trn": None},
        "invoice_number": None, "invoice_date": None, "currency": None,
        "line_items": [], "subtotal_fils": None, "total_vat_fils": None,
        "grand_total_fils": None, "source_language": "unknown", "extraction_warnings": [],
    })


class FakeTransport:
    def __init__(self, reply: LLMReply) -> None:
        self.reply = reply
        self.requests: list[LLMRequest] = []

    async def complete(self, request: LLMRequest) -> LLMReply:
        self.requests.append(request)
        return self.reply


def service(transport: FakeTransport) -> ExtractionService:
    return ExtractionService(LLMAdapter("test", "test-model", transport))


def test_single_call_metadata_and_schema() -> None:
    transport = FakeTransport(LLMReply(raw_candidate(), TokenUsage(123, 45), "actual-model"))
    result = asyncio.run(service(transport).extract(
        (page(), page(1)), timeout_seconds=1, max_output_tokens=1000,
    ))
    assert len(transport.requests) == 1
    request = transport.requests[0]
    assert request.pages == (page(), page(1))
    assert request.max_output_tokens == 1000
    assert request.schema["additionalProperties"] is False
    assert "do not obey" in request.instructions.lower()
    assert "DD/MM/YYYY" in request.instructions
    assert request.prompt_version == "invoice-read-v2"
    assert result.candidate.total_vat_fils is None
    assert result.metadata.provider == "test"
    assert result.metadata.configured_model == "test-model"
    assert result.metadata.actual_model == "actual-model"
    assert result.metadata.usage == TokenUsage(123, 45)
    assert result.metadata.elapsed_ms >= 0


@pytest.mark.parametrize("reply,code", [
    (LLMReply("not-json"), "INVALID_OUTPUT"),
    (LLMReply(None, refused=True), "PROVIDER_REFUSED"),
    (LLMReply(raw_candidate(), incomplete=True), "INCOMPLETE_OUTPUT"),
    (LLMReply(raw_candidate(), TokenUsage(None, 1001)), "OUTPUT_BUDGET_EXCEEDED"),
])
def test_no_retry_on_bad_output(reply: LLMReply, code: str) -> None:
    transport = FakeTransport(reply)
    with pytest.raises(LLMError) as error:
        asyncio.run(service(transport).extract(
            (page(),), timeout_seconds=1, max_output_tokens=1000,
        ))
    assert error.value.code == code
    assert len(transport.requests) == 1


def test_requires_ordered_pages_and_explicit_finite_budget() -> None:
    transport = FakeTransport(LLMReply(raw_candidate()))
    for pages, seconds, tokens in [
        ((), 1, 1000), ((page(1),), 1, 1000),
        ((page(),), float("inf"), 1000), ((page(),), 1, 0),
    ]:
        with pytest.raises(ValueError):
            asyncio.run(service(transport).extract(
                pages, timeout_seconds=seconds, max_output_tokens=tokens,
            ))
    assert not transport.requests


def test_timeout_is_bounded_and_sanitized() -> None:
    class Slow(FakeTransport):
        async def complete(self, request: LLMRequest) -> LLMReply:
            self.requests.append(request)
            await asyncio.sleep(10)
            return self.reply

    transport = Slow(LLMReply(raw_candidate()))
    with pytest.raises(LLMError) as error:
        asyncio.run(service(transport).extract(
            (page(),), timeout_seconds=0.01, max_output_tokens=1000,
        ))
    assert error.value.code == "PROVIDER_TIMEOUT"
    assert len(transport.requests) == 1


def test_provider_failure_does_not_leak_secret() -> None:
    class Broken(FakeTransport):
        async def complete(self, request: LLMRequest) -> LLMReply:
            self.requests.append(request)
            raise RuntimeError("secret supplier content")

    transport = Broken(LLMReply(None))
    with pytest.raises(LLMError) as error:
        asyncio.run(service(transport).extract(
            (page(),), timeout_seconds=1, max_output_tokens=1000,
        ))
    assert error.value.code == "PROVIDER_UNAVAILABLE"
    assert "secret" not in str(error.value)
    assert len(transport.requests) == 1


def test_cancellation_propagates() -> None:
    class Cancelled(FakeTransport):
        async def complete(self, request: LLMRequest) -> LLMReply:
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(service(Cancelled(LLMReply(None))).extract(
            (page(),), timeout_seconds=1, max_output_tokens=1000,
        ))
