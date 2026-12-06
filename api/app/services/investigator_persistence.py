"""Attempt-scoped persistence for checked Investigator output.

The production worker has no configured Investigator runtime today. Its optional runtime
interface is deliberately narrow; only a ``CheckedInvestigation`` returned by the guarded
runtime can set ``recommendation_verified``. This is separate from ``line_verified``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol, cast
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.investigator import CheckedInvestigation
from app.agent.semantic_guard import TEMPLATES, validate_recommendation
from app.agent.state import RunEvent
from app.models.agent_run import AgentRun, AgentToolCall
from app.models.batch import Batch
from app.models.enums import (
    AgentRunStatus,
    FindingStatus,
    InvoiceStatus,
    ProcessingAttemptStatus,
)
from app.models.finding import InvoiceFinding
from app.models.invoice import Invoice, ProcessingAttempt
from app.schemas.agent import Decision, FindingContext, FindingScope, RuleId


class CheckedInvestigatorRuntime(Protocol):
    """Injected worker runtime that calls ``investigate_checked`` with its real adapters."""

    async def run_checked(
        self, *, scope: FindingScope, attempt_id: UUID
    ) -> tuple[FindingContext, CheckedInvestigation]:
        """Return the exact scoped context and guarded result for one current finding."""


@dataclass(frozen=True, slots=True)
class InvestigationTarget:
    scope: FindingScope
    attempt_id: UUID


def current_investigation_targets(
    session: Session, *, invoice_id: UUID, attempt_id: UUID
) -> list[InvestigationTarget]:
    """List open findings for the exact successful current attempt only."""
    invoice = session.scalar(
        select(Invoice).where(
            Invoice.id == invoice_id,
            Invoice.current_attempt_id == attempt_id,
            Invoice.status == InvoiceStatus.READY,
            Invoice.deleted_at.is_(None),
        )
    )
    attempt = session.scalar(
        select(ProcessingAttempt).where(
            ProcessingAttempt.id == attempt_id,
            ProcessingAttempt.invoice_id == invoice_id,
            ProcessingAttempt.status == ProcessingAttemptStatus.SUCCEEDED,
        )
    )
    if invoice is None or attempt is None:
        return []
    batch = session.get(Batch, invoice.batch_id)
    if batch is None:
        return []

    findings = list(
        session.scalars(
            select(InvoiceFinding)
            .where(
                InvoiceFinding.invoice_id == invoice.id,
                InvoiceFinding.attempt_id == attempt.id,
                InvoiceFinding.status == FindingStatus.OPEN,
            )
            .order_by(InvoiceFinding.id)
        )
    )
    return [
        InvestigationTarget(
            scope=FindingScope(
                client_id=str(batch.client_id),
                batch_id=str(batch.id),
                invoice_id=str(invoice.id),
                finding_id=str(finding.id),
                rule_id=cast(RuleId, finding.rule_id),
                ruleset_version=finding.ruleset_version,
            ),
            attempt_id=attempt.id,
        )
        for finding in findings
    ]


def _tool_calls(events: Sequence[RunEvent], run_id: UUID) -> list[AgentToolCall]:
    calls: list[AgentToolCall] = []
    admitted = [event for event in events if event.kind == "tool_admitted"]
    for sequence, start in enumerate(admitted, 1):
        result = next(
            (
                event
                for event in events
                if event.kind == "tool_result" and event.call_id == start.call_id
            ),
            None,
        )
        outcome = result.outcome if result is not None else "interrupted"
        calls.append(
            AgentToolCall(
                agent_run_id=run_id,
                sequence=sequence,
                tool_name=start.tool or "unknown",
                # Tool arguments and returned values can contain document content. Store
                # only bounded call outcome and opaque fact references from the trace.
                arguments_json={},
                result_json={
                    "outcome": outcome,
                    "fact_ids": list(result.fact_ids) if result is not None else [],
                },
                status=outcome,
                duration_ms=result.duration_ms if result is not None else None,
            )
        )
    return calls


def _verified_event(checked: CheckedInvestigation) -> RunEvent | None:
    if not checked.snapshot.events or checked.snapshot.status != "verified":
        return None
    event = checked.snapshot.events[-1]
    return event if event.kind == "verified" else None


def _revalidate_recommendation(context: FindingContext, checked: CheckedInvestigation) -> bool:
    """Recompute semantic approval from the scoped deterministic facts before persistence."""
    recommendation = checked.recommendation
    template = TEMPLATES.get(recommendation.template_id)
    if template is None or len(recommendation.fact_ids) != len(template.roles):
        return False
    try:
        decision = Decision.model_validate(
            {
                "kind": "recommendation",
                "tool": None,
                "action": recommendation.action,
                "template_id": recommendation.template_id,
                "evidence": [
                    {"role": role, "fact_id": fact_id}
                    for role, fact_id in zip(template.roles, recommendation.fact_ids, strict=True)
                ],
            }
        )
    except (TypeError, ValueError):
        return False
    return recommendation == validate_recommendation(context, decision, context.facts)


def _expected_scope(batch: Batch, invoice: Invoice, finding: InvoiceFinding) -> FindingScope:
    return FindingScope(
        client_id=str(batch.client_id),
        batch_id=str(batch.id),
        invoice_id=str(invoice.id),
        finding_id=str(finding.id),
        rule_id=cast(RuleId, finding.rule_id),
        ruleset_version=finding.ruleset_version,
    )


def persist_checked_investigation(
    session: Session,
    *,
    invoice_id: UUID,
    attempt_id: UUID,
    finding_id: UUID,
    context: FindingContext,
    checked: CheckedInvestigation,
) -> AgentRun | None:
    """Persist one result if its exact attempt/finding/client scope is still current.

    A repeated result for the same finding and attempt is immutable and returns the
    original row. Stale ownership returns ``None`` without writing anything.
    """
    invoice = session.scalar(select(Invoice).where(Invoice.id == invoice_id).with_for_update())
    attempt = session.scalar(
        select(ProcessingAttempt).where(ProcessingAttempt.id == attempt_id).with_for_update()
    )
    finding = session.scalar(
        select(InvoiceFinding).where(InvoiceFinding.id == finding_id).with_for_update()
    )
    if (
        invoice is None
        or attempt is None
        or finding is None
        or invoice.deleted_at is not None
        or invoice.current_attempt_id != attempt_id
        or invoice.status is not InvoiceStatus.READY
        or attempt.invoice_id != invoice_id
        or attempt.status is not ProcessingAttemptStatus.SUCCEEDED
        or finding.invoice_id != invoice_id
        or finding.attempt_id != attempt_id
        or finding.status is not FindingStatus.OPEN
    ):
        return None
    batch = session.get(Batch, invoice.batch_id)
    if batch is None:
        return None

    expected_scope = _expected_scope(batch, invoice, finding)
    if context.scope != expected_scope or checked.snapshot.scope != expected_scope:
        raise ValueError("Investigator result scope does not match the current finding")

    recommendation = checked.recommendation
    verified_event = _verified_event(checked)
    verified = (
        recommendation.verified is True
        and _revalidate_recommendation(context, checked)
        and verified_event is not None
        and verified_event.guard_version == recommendation.guard_version
        and verified_event.template_id == recommendation.template_id
        and set(verified_event.fact_ids) == set(recommendation.fact_ids)
    )
    if (recommendation.verified or checked.snapshot.status == "verified") and not verified:
        raise ValueError("Investigator verification event is incomplete")
    if checked.snapshot.status not in ("verified", "fallback"):
        raise ValueError("Investigator run is not terminal")

    facts_by_id = {fact.id: fact for fact in context.facts}
    refs: list[dict[str, str]] = []
    if verified:
        for fact_id in recommendation.fact_ids:
            fact = facts_by_id.get(fact_id)
            if fact is None or fact.scope != expected_scope:
                raise ValueError("Verified recommendation references an unknown fact")
            refs.append({"fact_id": fact.id, "role": fact.role})

    existing = session.scalar(
        select(AgentRun)
        .where(
            AgentRun.finding_id == finding_id,
            AgentRun.attempt_id == attempt_id,
        )
        .with_for_update()
    )
    if existing is not None:
        return existing

    model_events = [event for event in checked.snapshot.events if event.model is not None]
    model = model_events[-1].model if model_events else None
    run = AgentRun(
        invoice_id=invoice_id,
        finding_id=finding_id,
        attempt_id=attempt_id,
        status=AgentRunStatus.SUCCEEDED if verified else AgentRunStatus.FALLBACK,
        action=recommendation.action,
        provider=model.provider if model is not None else None,
        model=model.actual_model or model.model if model is not None else None,
        line_verified=False,
        recommendation_verified=verified,
        recommendation_en=recommendation.en,
        recommendation_ar=recommendation.ar,
        report_treatment=recommendation.report_treatment,
        guard_version=recommendation.guard_version,
        template_id=recommendation.template_id,
        fact_refs_json=refs,
        finished_at=checked.snapshot.events[-1].at,
    )
    session.add(run)
    session.flush()
    session.add_all(_tool_calls(checked.snapshot.events, run.id))
    session.flush()
    return run


def persist_failed_investigation(
    session: Session, *, target: InvestigationTarget
) -> AgentRun | None:
    """Record a sanitized failed attempt without inventing a recommendation."""
    invoice_id = UUID(target.scope.invoice_id)
    finding_id = UUID(target.scope.finding_id)
    invoice = session.scalar(select(Invoice).where(Invoice.id == invoice_id).with_for_update())
    attempt = session.scalar(
        select(ProcessingAttempt).where(ProcessingAttempt.id == target.attempt_id).with_for_update()
    )
    finding = session.scalar(
        select(InvoiceFinding).where(InvoiceFinding.id == finding_id).with_for_update()
    )
    if (
        invoice is None
        or attempt is None
        or finding is None
        or invoice.current_attempt_id != target.attempt_id
        or invoice.status is not InvoiceStatus.READY
        or attempt.invoice_id != invoice_id
        or attempt.status is not ProcessingAttemptStatus.SUCCEEDED
        or finding.invoice_id != invoice_id
        or finding.attempt_id != target.attempt_id
        or finding.status is not FindingStatus.OPEN
    ):
        return None

    existing = session.scalar(
        select(AgentRun)
        .where(
            AgentRun.finding_id == finding_id,
            AgentRun.attempt_id == target.attempt_id,
        )
        .with_for_update()
    )
    if existing is not None:
        return existing

    run = AgentRun(
        invoice_id=invoice_id,
        finding_id=finding_id,
        attempt_id=target.attempt_id,
        status=AgentRunStatus.FAILED,
        line_verified=False,
        recommendation_verified=False,
        fact_refs_json=[],
        finished_at=datetime.now(UTC),
    )
    session.add(run)
    session.flush()
    return run
