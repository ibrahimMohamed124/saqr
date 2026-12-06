import asyncio
import json
from collections.abc import Callable
from typing import TypeVar
from uuid import uuid4

import pytest

from app.core.config import Settings
from app.integrations.llm_provider import LLMError, LLMReply, LLMRequest, TokenUsage
from app.schemas.agent import FindingScope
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


class FakeTransport:
    def __init__(self, *responses: dict[str, object] | BaseException) -> None:
        self.responses = list(responses)
        self.calls = 0

    async def complete(self, request: LLMRequest) -> LLMReply:
        self.calls += 1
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
    _ctx, checked = asyncio.run(runtime(transport, investigator_max_retries=1).run_checked(
        scope=scope(), attempt_id=uuid4()))
    assert transport.calls == 2 and not checked.recommendation.verified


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
