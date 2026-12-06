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

from app.models.batch import Batch
from app.models.enums import FindingStatus, InvoiceStatus, ProcessingAttemptStatus
from app.models.finding import InvoiceFinding
from app.models.invoice import Invoice, ProcessingAttempt
from app.schemas.agent import Fact, FindingContext, FindingScope

FactValue = str | int | bool
_TRN_FIELDS = {"supplier.trn": "supplier_trn_status", "buyer.trn": "buyer_trn_status"}


def _is_int(value: object) -> bool:
    return type(value) is int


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
            if evidence.get("source_document_absence_confirmed") is False:
                return {_TRN_FIELDS[field_key]: "uncertain"}
            return {}
        return {"missing_field": field_key}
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
    return build_context(scope, finding.evidence_json or {}, finding.field_key)
