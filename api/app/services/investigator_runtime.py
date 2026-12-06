"""Configured Investigator runtime wired into the processing worker.

It implements ``CheckedInvestigatorRuntime``: scope revalidation against the database,
a fresh shared execution budget per run, bounded concurrency and bounded transient retries.
Results still flow through ``investigate_checked`` (semantic guard) and then through
``persist_checked_investigation``, which re-validates before anything is stored.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from app.agent.investigator import (
    CheckedInvestigation,
    InvestigatorBudget,
    investigate_checked,
)
from app.agent.tools import EvidenceSource, ToolResult
from app.core.config import Settings
from app.db.session import get_sessionmaker
from app.integrations.execution_budget import ExecutionBudget, ExecutionLimits
from app.integrations.llm_provider import LLMAdapter, LLMRequest, LLMTransport
from app.integrations.openai_compatible import OpenAICompatibleTransport
from app.integrations.openai_responses import OpenAIResponsesTransport
from app.schemas.agent import FindingContext, FindingScope
from app.services.investigator_context import load_finding_context

logger = logging.getLogger(__name__)
_TRANSIENT = frozenset({"failed", "timeout"})


class _ProcessInvestigatorSlots:
    """Share one concurrency cap across runtimes, tasks, and event loops in this process."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._limit: int | None = None
        self._active = 0

    def configure(self, limit: int) -> None:
        with self._lock:
            if self._limit is None:
                self._limit = limit
            elif self._limit != limit:
                raise RuntimeError(
                    "INVESTIGATOR_MAX_CONCURRENCY must be consistent within one process"
                )

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        while True:
            with self._lock:
                if self._limit is None:
                    raise RuntimeError("Investigator concurrency limit is not configured")
                if self._active < self._limit:
                    self._active += 1
                    break
            # Use a thread-safe counter instead of an event-loop-bound Semaphore so
            # runtimes created on different loops still share the process limit.
            await asyncio.sleep(0.01)

        try:
            yield
        finally:
            with self._lock:
                self._active -= 1


_PROCESS_INVESTIGATOR_SLOTS = _ProcessInvestigatorSlots()


class UnavailableEvidenceSource:
    """Honest placeholder: no tool backend is implemented, so every lookup is unavailable.

    No facts are fabricated; the model can still propose a template that the guard verifies
    against the original rule facts, otherwise the result falls back to manual review.
    """

    async def _unavailable(self, context: FindingContext) -> ToolResult:
        return ToolResult(scope=context.scope, status="unavailable", facts=())

    supplier_lookup = similar_invoices = rule_source_lookup = vat_calculator = _unavailable


def estimate_input_tokens(request: LLMRequest) -> int:
    """Conservative admission estimate: UTF-8 bytes of everything sent (>= token count)."""
    size = len(request.instructions.encode("utf-8"))
    size += len((request.text_context or "").encode("utf-8"))
    size += len(json.dumps(request.schema, separators=(",", ":")).encode("utf-8"))
    return max(1, size + 256)


def build_transport(settings: Settings) -> tuple[str, LLMTransport] | None:
    """Return (provider, transport) when fully configured, else None (no fake fallback)."""
    provider = settings.llm_provider.strip().lower()
    model = settings.llm_model.strip()
    if not model:
        return None
    if provider == "openai" and settings.llm_api_key.strip():
        return provider, OpenAIResponsesTransport(settings.llm_api_key)
    if provider == "openai_compatible" and settings.llm_base_url.strip():
        return provider, OpenAICompatibleTransport(
            settings.llm_base_url, settings.llm_api_key or None
        )
    return None


class ConfiguredInvestigatorRuntime:
    def __init__(
        self,
        settings: Settings,
        provider: str,
        transport: LLMTransport,
        *,
        evidence_source: EvidenceSource | None = None,
    ) -> None:
        self._settings = settings
        self._provider = provider
        self._transport = transport
        self._source: EvidenceSource = evidence_source or UnavailableEvidenceSource()
        self._slots = _PROCESS_INVESTIGATOR_SLOTS
        self._slots.configure(settings.investigator_max_concurrency)

    def _run_parts(self) -> tuple[LLMAdapter, InvestigatorBudget]:
        s = self._settings
        budget = ExecutionBudget(
            ExecutionLimits(
                timeout_seconds=s.investigator_timeout_seconds,
                max_model_calls=s.investigator_max_model_calls,
                max_input_tokens=s.investigator_max_input_tokens,
                max_output_tokens=s.investigator_output_tokens_per_call
                * s.investigator_max_model_calls,
                max_retries=0,
                max_tool_calls=s.investigator_max_tool_calls,
                max_concurrent_calls=1,
            ),
            estimate_input_tokens,
        )
        adapter = LLMAdapter(
            self._provider, s.llm_model, self._transport, execution_budget=budget
        )
        limits = InvestigatorBudget(
            timeout_seconds=s.investigator_timeout_seconds,
            max_model_calls=s.investigator_max_model_calls,
            max_tool_calls=s.investigator_max_tool_calls,
            max_output_tokens_per_call=s.investigator_output_tokens_per_call,
            max_total_output_tokens=s.investigator_output_tokens_per_call
            * s.investigator_max_model_calls,
            max_context_bytes=16_384,
            max_tool_result_bytes=8_192,
            max_facts=64,
        )
        return adapter, limits

    def _load(self, scope: FindingScope, attempt_id: UUID) -> FindingContext | None:
        with get_sessionmaker()() as session:
            return load_finding_context(session, scope=scope, attempt_id=attempt_id)

    async def run_checked(
        self, *, scope: FindingScope, attempt_id: UUID
    ) -> tuple[FindingContext, CheckedInvestigation]:
        context = await asyncio.to_thread(self._load, scope, attempt_id)
        if context is None or context.scope != scope:
            raise ValueError("STALE_INVESTIGATION_SCOPE")  # worker records no fake result
        async with self._slots.slot():
            result: CheckedInvestigation | None = None
            for attempt_no in range(self._settings.investigator_max_retries + 1):
                adapter, limits = self._run_parts()
                result = await investigate_checked(
                    run_id=f"{scope.finding_id}:run{attempt_no + 1}",
                    context=context,
                    adapter=adapter,
                    source=self._source,
                    budget=limits,
                )
                if not _is_transient_failure(result):
                    break
                logger.info(
                    "investigator_transient_failure finding_id=%s try=%s",
                    scope.finding_id,
                    attempt_no + 1,
                )
        assert result is not None
        return context, result


def _is_transient_failure(result: CheckedInvestigation) -> bool:
    snapshot = result.snapshot
    if snapshot.status != "fallback":
        return False
    results = [event for event in snapshot.events if event.kind == "model_result"]
    return bool(results) and results[-1].outcome in _TRANSIENT


def build_default_investigator_runtime(
    settings: Settings, *, is_demo: bool
) -> ConfiguredInvestigatorRuntime | None:
    """None unless explicitly enabled AND a provider is fully configured. Never for demo."""
    if is_demo or not settings.investigator_enabled:
        return None
    configured = build_transport(settings)
    if configured is None:
        logger.warning("investigator_enabled_but_provider_not_configured")
        return None
    provider, transport = configured
    return ConfiguredInvestigatorRuntime(settings, provider, transport)
