"""Read-only, attempt-scoped retrieval for persisted R4 candidate references."""

import asyncio
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from sqlalchemy.orm import Session

from app.agent.tools import ToolResult
from app.agent.worker_bridge import ScopedRuleEvidence
from app.db.session import get_sessionmaker
from app.models.finding import InvoiceFinding
from app.models.invoice import Invoice
from app.rules.duplicate import InvoiceIdentity, find_duplicates
from app.rules.ruleset import load_ruleset
from app.schemas.agent import Fact, FindingContext, ToolName
from app.services.investigator_context import (
    eligible_duplicate_candidates,
    load_finding_context,
)


def _identity(row: Invoice, client_id: str) -> InvoiceIdentity:
    stored = row.extracted_data_json or {}
    processing = stored.get("processing")
    complete = isinstance(processing, dict) and processing.get("extraction_complete") is True
    return InvoiceIdentity(
        invoice_id=str(row.id), client_id=client_id, supplier_key=row.supplier_key,
        invoice_number=row.invoice_number, invoice_date=row.invoice_date,
        grand_total_fils=row.grand_total_fils, extraction_complete=complete,
        deleted=row.deleted_at is not None, batch_id=str(row.batch_id),
    )


def _similar_count(
    session: Session, context: FindingContext, attempt_id: UUID, ruleset_path: str,
) -> int | None:
    if context.scope.rule_id != "R4_POSSIBLE_DUPLICATE":
        return None
    current = load_finding_context(session, scope=context.scope, attempt_id=attempt_id)
    if current is None or current != context or not current.facts:
        return None
    finding = session.get(InvoiceFinding, UUID(context.scope.finding_id))
    subject = session.get(Invoice, UUID(context.scope.invoice_id))
    if finding is None or subject is None or not subject.supplier_key:
        return None
    if (
        finding.field_key != "invoice_number"
        or finding.message_template_id != "r4.possible_duplicate"
    ):
        return None
    path = Path(ruleset_path)
    if not path.is_absolute() and not path.is_file():
        path = Path(__file__).resolve().parents[2] / path
    ruleset = load_ruleset(path)
    if ruleset.version != context.scope.ruleset_version or not ruleset.possible_duplicate.enabled:
        return None
    client_id = UUID(context.scope.client_id)
    rows = eligible_duplicate_candidates(
        session, subject=subject, client_id=client_id, evidence=finding.evidence_json or {},
    )
    identity = _identity(subject, str(client_id))
    if identity.extraction_complete is not True:
        return None
    return len(find_duplicates(
        identity, (_identity(row, str(client_id)) for row in rows), ruleset,
    ))


@dataclass(frozen=True, slots=True)
class PersistedRuleEvidence(ScopedRuleEvidence):
    """Only R4 candidate rechecks and existing R2 arithmetic; no arbitrary search."""

    attempt_id: UUID
    ruleset_path: str

    def available_tools(self, context: FindingContext) -> tuple[ToolName, ...]:
        if context == self.context and context.scope.rule_id == "R4_POSSIBLE_DUPLICATE":
            if any(
                f.role == "possible_duplicate" and f.value is True and f.source == "rule"
                for f in context.facts
            ):
                return ("similar_invoices",)
        return ScopedRuleEvidence.available_tools(self, context)

    def _load_count(self, context: FindingContext) -> int | None:
        with get_sessionmaker()() as session:
            return _similar_count(session, context, self.attempt_id, self.ruleset_path)

    async def similar_invoices(self, context: FindingContext) -> ToolResult:
        if "similar_invoices" not in self.available_tools(context):
            return ToolResult(scope=context.scope, status="unavailable", facts=())
        count = await asyncio.to_thread(self._load_count, context)
        if count is None:
            return ToolResult(scope=context.scope, status="unavailable", facts=())
        if count == 0:
            return ToolResult(scope=context.scope, status="not_found", facts=())
        return ToolResult(
            scope=context.scope, status="found",
            facts=(Fact(
                id="similar:count", role="retained_duplicate_count", value=count,
                scope=context.scope, source="similar_invoices",
            ),),
        )
