import asyncio
import json
from collections.abc import Callable
from typing import TypeVar
from uuid import uuid4

import pytest

from app.core.config import Settings
from app.integrations.llm_provider import LLMError, LLMReply, LLMRequest, TokenUsage
from app.schemas.agent import FindingContext, FindingScope
from app.services import processing
from app.services.investigator_context import build_context
from app.services.investigator_runtime import (
    ConfiguredInvestigatorRuntime,
    build_default_investigator_runtime,
)

BASE = "http://127.0.0.1:8000/v1"
_T = TypeVar("_T")


@pytest.fixture(autouse=True)
def run_mocked_loads_inline(monkeypatch: pytest.MonkeyPatch) -> None:
    async def inline_to_thread(
        function: Callable[..., _T], *args: object, **kwargs: object
    ) -> _T:
        return function(*args, **kwargs)

    monkeypatch.setattr(asyncio, "to_thread", inline_to_thread)


def settings(**kw: object) -> Settings:
    values: dict[str, object] = dict(
        investigator_enabled=True, llm_provider="openai_compatible",
        llm_model="org/local", llm_base_url=BASE,
    )
    values.update(kw)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def scope() -> FindingScope:
    return FindingScope(
        client_id="c1", batch_id="b1", invoice_id="i1", finding_id="f1",
        rule_id="R3_CHECK_RECORD", ruleset_version="v1",
    )


def vat_scope() -> FindingScope:
    return FindingScope(
        client_id="c1", batch_id="b1", invoice_id="i1", finding_id="f1",
        rule_id="R2_VAT_ARITHMETIC", ruleset_version="demo-provisional-2026-12-03",
    )


class FakeTransport:
    def __init__(self, *responses: dict[str, object] | BaseException) -> None:
        self.responses = list(responses)
        self.calls = 0
        self.requests: list[LLMRequest] = []

    async def complete(self, request: LLMRequest) -> LLMReply:
        self.calls += 1
        self.requests.append(request)
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return LLMReply(json.dumps(item), TokenUsage(50, 10), "org/local")


class ActiveCallTracker:
    def __init__(self) -> None:
        self.active = 0
        self.maximum = 0
        self.calls = 0


class DelayedTransport:
    def __init__(self, tracker: ActiveCallTracker) -> None:
        self.tracker = tracker

    async def complete(self, request: LLMRequest) -> LLMReply:
        self.tracker.active += 1
        self.tracker.calls += 1
        self.tracker.maximum = max(self.tracker.maximum, self.tracker.active)
        try:
            await asyncio.sleep(0.02)
            return LLMReply(json.dumps(GOOD), TokenUsage(50, 10), "org/local")
        finally:
            self.tracker.active -= 1


GOOD = {
    "kind": "recommendation", "tool": None, "action": "REQUEST_MISSING_RECORD",
    "template_id": "missing_record",
    "evidence": [
        {"role": "check_record_attached", "fact_id": "f1:check_record_attached"},
        {"role": "purchase_threshold_met", "fact_id": "f1:purchase_threshold_met"},
    ],
}


def runtime(transport: FakeTransport, **kw: object) -> ConfiguredInvestigatorRuntime:
    rt = ConfiguredInvestigatorRuntime(settings(**kw), "openai_compatible", transport)
    ctx = build_context(scope(), {"check_record_attached": False, "requires_record": True},
                        "check_record")
    rt._load = lambda _s, _a: ctx  # type: ignore[method-assign]
    return rt


@pytest.mark.parametrize("kw", [
    {"investigator_enabled": False}, {"llm_provider": "mock"}, {"llm_model": ""},
    {"llm_base_url": ""},
])
def test_runtime_not_built_when_disabled_or_unconfigured(kw: dict[str, object]) -> None:
    assert build_default_investigator_runtime(settings(**kw), is_demo=False) is None


def test_runtime_never_built_for_demo_batches() -> None:
    assert build_default_investigator_runtime(settings(), is_demo=True) is None


def test_runtime_built_for_local_compatible_endpoint() -> None:
    assert build_default_investigator_runtime(settings(), is_demo=False) is not None


def test_concurrency_limit_is_shared_across_runtime_instances() -> None:
    limit = settings().investigator_max_concurrency
    tracker = ActiveCallTracker()
    runtimes = [
        runtime(
            DelayedTransport(tracker),
            investigator_max_concurrency=limit,
        )
        for _ in range(limit + 3)
    ]

    async def run_all() -> None:
        await asyncio.gather(
            *(
                rt.run_checked(scope=scope(), attempt_id=uuid4())
                for rt in runtimes
            )
        )

    asyncio.run(run_all())

    assert tracker.calls == len(runtimes)
    assert 1 <= tracker.maximum <= limit


def test_valid_decision_is_guard_verified() -> None:
    _ctx, checked = asyncio.run(runtime(FakeTransport(GOOD)).run_checked(
        scope=scope(), attempt_id=uuid4()))
    assert checked.recommendation.verified and checked.snapshot.status == "verified"


def test_malformed_provider_output_never_verifies() -> None:
    bad = {"kind": "recommendation", "unexpected": True}
    _ctx, checked = asyncio.run(runtime(FakeTransport(bad)).run_checked(
        scope=scope(), attempt_id=uuid4()))
    assert not checked.recommendation.verified
    assert checked.recommendation.template_id == "manual_review"


def test_timeout_retries_are_bounded_and_fall_back() -> None:
    transport = FakeTransport(LLMError("PROVIDER_TIMEOUT"), LLMError("PROVIDER_TIMEOUT"))
    _ctx, checked = asyncio.run(runtime(
        transport, investigator_max_retries=1, investigator_max_input_tokens=64000,
    ).run_checked(scope=scope(), attempt_id=uuid4()))
    assert transport.calls == 2 and not checked.recommendation.verified
    assert checked.snapshot.model_calls == 2
    assert [request.is_retry for request in transport.requests] == [False, True]


def test_invalid_output_is_not_retried() -> None:
    transport = FakeTransport({"kind": "bad"}, GOOD)
    asyncio.run(runtime(transport, investigator_max_retries=2).run_checked(
        scope=scope(), attempt_id=uuid4()))
    assert transport.calls == 1


def test_stale_scope_is_rejected_without_calling_provider() -> None:
    transport = FakeTransport(GOOD)
    rt = runtime(transport)
    rt._load = lambda _s, _a: None  # type: ignore[method-assign]
    with pytest.raises(ValueError):
        asyncio.run(rt.run_checked(scope=scope(), attempt_id=uuid4()))
    assert transport.calls == 0


def test_worker_default_resolves_runtime_from_configuration() -> None:
    # The worker's default sentinel means "resolve from settings"; None disables it.
    assert processing.USE_CONFIGURED_RUNTIME is not None


VAT_TOOL = {
    "kind": "tool", "tool": "vat_calculator",
    "action": None, "template_id": None, "evidence": [],
}
VAT_RECOMMENDATION = {
    "kind": "recommendation", "tool": None,
    "action": "REQUEST_CORRECTED_INVOICE", "template_id": "vat_mismatch",
    "evidence": [
        {"role": "stated_vat", "fact_id": "f1:stated_vat"},
        {"role": "expected_vat", "fact_id": "f1:expected_vat"},
    ],
}


def test_default_runtime_uses_scoped_persisted_vat_calculation() -> None:
    transport = FakeTransport(VAT_TOOL, VAT_RECOMMENDATION)
    rt = ConfiguredInvestigatorRuntime(settings(), "openai_compatible", transport)
    context = build_context(
        vat_scope(),
        {
            "mismatch_field": "totals.total_vat_fils",
            "extracted_fils": 700,
            "recomputed_fils": 750,
        },
        "totals.total_vat_fils",
    )
    rt._load = lambda _scope, _attempt: context  # type: ignore[method-assign]

    _loaded, checked = asyncio.run(
        rt.run_checked(scope=vat_scope(), attempt_id=uuid4())
    )

    assert checked.snapshot.status == "verified"
    assert checked.snapshot.tool_calls == 1
    assert checked.recommendation.verified is True
    assert transport.calls == 2
    first_context = transport.requests[0].text_context
    second_context = transport.requests[1].text_context
    assert first_context is not None and second_context is not None
    first = json.loads(first_context)
    second = json.loads(second_context)
    assert "vat_calculator" in first["available_tools"]
    assert second["lookup_status"]["vat_calculator"] == "found"
    calculation = next(
        fact for fact in second["facts"] if fact["role"] == "recomputed_vat"
    )
    assert calculation == {
        "id": "calc:f1:expected_vat",
        "role": "recomputed_vat",
        "value": 750,
        "source": "vat_calculator",
    }
    # The candidate still has to cite the original rule-owned facts.
    assert checked.recommendation.fact_ids == ("f1:stated_vat", "f1:expected_vat")
    assert "client_id" not in second_context
    assert "invoice_id" not in second_context


def test_transient_retry_can_verify_without_resetting_trace() -> None:
    transport = FakeTransport(LLMError("PROVIDER_UNAVAILABLE"), GOOD)
    _, checked = asyncio.run(runtime(
        transport, investigator_max_input_tokens=64000,
    ).run_checked(scope=scope(), attempt_id=uuid4()))
    assert checked.recommendation.verified
    assert checked.snapshot.model_calls == 2
    assert [request.is_retry for request in transport.requests] == [False, True]
    assert len({request.correlation_id for request in transport.requests}) == 2


def test_retry_cannot_reset_model_cap() -> None:
    transport = FakeTransport(LLMError("PROVIDER_TIMEOUT"), GOOD)
    _, checked = asyncio.run(runtime(
        transport, investigator_max_model_calls=1,
    ).run_checked(scope=scope(), attempt_id=uuid4()))
    assert not checked.recommendation.verified
    assert transport.calls == 1


def test_refusal_is_not_transient() -> None:
    transport = FakeTransport(LLMError("PROVIDER_REFUSED"), GOOD)
    _, checked = asyncio.run(runtime(transport).run_checked(scope=scope(), attempt_id=uuid4()))
    assert not checked.recommendation.verified
    assert transport.calls == 1


def test_retry_preserves_previous_tool_trace() -> None:
    transport = FakeTransport(VAT_TOOL, LLMError("PROVIDER_TIMEOUT"), VAT_RECOMMENDATION)
    rt = ConfiguredInvestigatorRuntime(
        settings(investigator_max_input_tokens=64000), "openai_compatible", transport,
    )
    context = build_context(
        vat_scope(),
        {"mismatch_field": "totals.total_vat_fils", "extracted_fils": 700,
         "recomputed_fils": 750},
        "totals.total_vat_fils",
    )
    rt._load = lambda _scope, _attempt: context  # type: ignore[method-assign]
    _, checked = asyncio.run(rt.run_checked(scope=vat_scope(), attempt_id=uuid4()))
    assert checked.recommendation.verified
    assert checked.snapshot.model_calls == 3
    assert checked.snapshot.tool_calls == 1
    assert [request.is_retry for request in transport.requests] == [False, False, True]
    assert transport.requests[1].text_context == transport.requests[2].text_context


def test_retry_cannot_reset_input_reservation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.services.investigator_runtime.estimate_input_tokens", lambda _request: 100,
    )
    transport = FakeTransport(LLMError("PROVIDER_UNAVAILABLE"), GOOD)
    _, checked = asyncio.run(runtime(
        transport, investigator_max_input_tokens=150,
    ).run_checked(scope=scope(), attempt_id=uuid4()))
    assert not checked.recommendation.verified
    assert transport.calls == 1
    assert checked.snapshot.events[-1].outcome == "budget_exhausted"


def test_context_without_facts_skips_model_call() -> None:
    transport = FakeTransport(GOOD)
    rt = runtime(transport)
    rt._load = lambda s, _a: FindingContext(scope=s, facts=())  # type: ignore[method-assign]
    _, checked = asyncio.run(rt.run_checked(scope=scope(), attempt_id=uuid4()))
    assert transport.calls == 0
    assert not checked.recommendation.verified
    assert checked.snapshot.model_calls == 0
    assert checked.snapshot.events[-1].outcome == "manual_review"
