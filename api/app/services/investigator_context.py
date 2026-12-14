"""Trusted Investigator facts derived only from persisted deterministic rule evidence.

The model never supplies facts. Each fact below is a verbatim projection of a value the
rule engine stored on the finding. Anything ambiguous or unconfirmed is omitted or mapped
to the conservative status, so the semantic guard falls back to manual review.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.worker_bridge import TrustedFinding, prepare_context
from app.models.batch import Batch
from app.models.enums import FindingStatus, InvoiceStatus, ProcessingAttemptStatus
from app.models.finding import InvoiceFinding
from app.models.invoice import Invoice, ProcessingAttempt
from app.schemas.agent import Fact, FindingContext, FindingScope

FactValue = str | int | bool
_TRN_FIELDS = {"supplier.trn": "supplier_trn_status", "buyer.trn": "buyer_trn_status"}


def _is_int(value: object) -> bool:
    return type(value) is int


# Same retained-candidate statuses as the deterministic R4 rule (processing.py).
RETAINED_CANDIDATE_STATUSES = (InvoiceStatus.READY, InvoiceStatus.NEEDS_MANUAL_REVIEW)


def candidate_ids(evidence: dict[str, Any]) -> tuple[UUID, ...]:
    """Persisted R4 candidate references; any malformed entry fails closed."""
    candidates = evidence.get("candidates")
    if (
        evidence.get("scope") != "same_client_all_batches"
        or not isinstance(candidates, list) or not 1 <= len(candidates) <= 128
    ):
        return ()
    ids: list[UUID] = []
    for candidate in candidates:
        ref = candidate.get("candidate_invoice_id") if isinstance(candidate, dict) else None
        if not isinstance(ref, str):
            return ()
        try:
            ids.append(UUID(ref))
        except ValueError:
            return ()
    return tuple(dict.fromkeys(ids))


def _extraction_complete(row: Invoice) -> bool:
    processing = (row.extracted_data_json or {}).get("processing")
    return isinstance(processing, dict) and processing.get("extraction_complete") is True


def eligible_duplicate_candidates(
    session: Session, *, subject: Invoice, client_id: UUID, evidence: dict[str, Any],
) -> list[Invoice]:
    """Single eligibility definition for persisted R4 candidates, shared by context and tool.

    Mirrors the rule's retained set: same client and supplier, not deleted, retained status,
    current successful attempt and complete extraction.
    """
    ids = candidate_ids(evidence)
    if not ids or not subject.supplier_key:
        return []
    rows = session.scalars(
        select(Invoice)
        .join(Batch, Batch.id == Invoice.batch_id)
        .join(ProcessingAttempt, ProcessingAttempt.id == Invoice.current_attempt_id)
        .where(
            Invoice.id.in_(ids),
            Invoice.id != subject.id,
            Batch.client_id == client_id,
            Invoice.supplier_key == subject.supplier_key,
            Invoice.deleted_at.is_(None),
            Invoice.status.in_(RETAINED_CANDIDATE_STATUSES),
            ProcessingAttempt.invoice_id == Invoice.id,
            ProcessingAttempt.status == ProcessingAttemptStatus.SUCCEEDED,
        )
    )
    return [row for row in rows if _extraction_complete(row)]


def rule_fact_values(
    rule_id: str, field_key: str, evidence: dict[str, Any]
) -> dict[str, FactValue]:
    """Map persisted rule evidence to template roles; unknown shapes yield no facts."""
    if rule_id == "R2_VAT_ARITHMETIC":
        # Only the VAT-total mismatch matches the vat_mismatch template's meaning.
        if (
            field_key == "totals.total_vat_fils"
            and evidence.get("mismatch_field") == "totals.total_vat_fils"
            and _is_int(evidence.get("extracted_fils"))
            and _is_int(evidence.get("recomputed_fils"))
        ):
            return {
                "stated_vat": evidence["extracted_fils"],
                "expected_vat": evidence["recomputed_fils"],
            }
        return {}
    if rule_id == "R1_REQUIRED_DETAILS":
        if evidence.get("field_key") != field_key:
            return {}
        if field_key in _TRN_FIELDS:
            # The rule records an extraction gap with source absence NOT confirmed, so the
            # honest status is "uncertain"; "missing" would overstate the evidence.
            if (
                evidence.get("field_state") == "extraction_gap"
                and evidence.get("source_document_absence_confirmed") is False
            ):
                return {_TRN_FIELDS[field_key]: "uncertain"}
            return {}
        # Extraction gaps never establish source-document absence.
        return {}
    if rule_id == "R3_CHECK_RECORD":
        attached, required = evidence.get("check_record_attached"), evidence.get("requires_record")
        if type(attached) is bool and type(required) is bool:
            return {"check_record_attached": attached, "purchase_threshold_met": required}
        return {}
    if rule_id == "R4_POSSIBLE_DUPLICATE":
        candidates = evidence.get("candidates")
        # Several candidates make "the" duplicate reference ambiguous: fail closed.
        if isinstance(candidates, list) and len(candidates) == 1 and isinstance(
            candidates[0], dict
        ):
            ref = candidates[0].get("candidate_invoice_id")
            if isinstance(ref, str) and ref.strip():
                return {"possible_duplicate": True, "candidate_invoice_ref": ref}
        return {}
    return {}


def build_context(
    scope: FindingScope, evidence: dict[str, Any], field_key: str
) -> FindingContext:
    values = rule_fact_values(scope.rule_id, field_key, evidence)
    facts = tuple(
        Fact(
            id=f"{scope.finding_id}:{role}",
            role=role,
            value=value,
            scope=scope,
            source="rule",
        )
        for role, value in sorted(values.items())
    )
    return FindingContext(scope=scope, facts=facts)


def load_finding_context(
    session: Session, *, scope: FindingScope, attempt_id: UUID
) -> FindingContext | None:
    """Rebuild the scoped context if, and only if, the scope is still current and open."""
    finding = session.get(InvoiceFinding, UUID(scope.finding_id))
    invoice = session.get(Invoice, UUID(scope.invoice_id))
    attempt = session.get(ProcessingAttempt, attempt_id)
    if finding is None or invoice is None or attempt is None:
        return None
    batch = session.scalar(select(Batch).where(Batch.id == invoice.batch_id))
    if (
        batch is None
        or invoice.deleted_at is not None
        or invoice.current_attempt_id != attempt_id
        or invoice.status is not InvoiceStatus.READY
        or attempt.invoice_id != invoice.id
        or attempt.status is not ProcessingAttemptStatus.SUCCEEDED
        or finding.invoice_id != invoice.id
        or finding.attempt_id != attempt_id
        or finding.status is not FindingStatus.OPEN
        or str(batch.client_id) != scope.client_id
        or str(batch.id) != scope.batch_id
        or finding.rule_id != scope.rule_id
        or finding.ruleset_version != scope.ruleset_version
    ):
        return None
    evidence = finding.evidence_json or {}
    eligible_ids: tuple[str, ...] = ()
    if scope.rule_id == "R4_POSSIBLE_DUPLICATE":
        eligible_ids = tuple(
            str(row.id) for row in eligible_duplicate_candidates(
                session, subject=invoice, client_id=batch.client_id, evidence=evidence,
            )
        )
    checked = prepare_context(TrustedFinding(
        scope=scope,
        attempt_id=str(attempt_id),
        current_attempt_id=str(invoice.current_attempt_id),
        status=finding.status.value,
        invoice_status=invoice.status.value,
        field_key=finding.field_key,
        message_template_id=finding.message_template_id,
        evidence=evidence,
        authorized=True,  # Scope bound to persisted rows above; not tenant authentication.
        eligible_duplicate_ids=eligible_ids,
    ))
    if checked is None:
        return FindingContext(scope=scope, facts=())
    # Preserve existing runtime IDs for persisted recommendation references.
    return FindingContext(scope=scope, facts=tuple(
        Fact(id=f"{scope.finding_id}:{fact.role}", role=fact.role,
             value=fact.value, scope=scope, source="rule")
        for fact in sorted(checked.facts, key=lambda fact: fact.role)
    ))
