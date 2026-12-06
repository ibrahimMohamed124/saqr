"""Deterministic client-report facts and localized summaries.

Supplier-note eligibility remains closed until the final A.05 policy is approved. This
module therefore counts only attempt-scoped report facts and never promotes provisional
Investigator ``report_treatment`` values into forward-ready messages.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.agent_run import AgentRun
from app.models.batch import Batch
from app.models.enums import (
    AgentRunStatus,
    BatchStatus,
    FindingStatus,
    InvoiceStatus,
    ProcessingAttemptStatus,
    ReportLanguage,
)
from app.models.finding import InvoiceFinding
from app.models.invoice import Invoice, ProcessingAttempt
from app.schemas.agent import safe_id

REPORT_TEMPLATE_ID = "client-summary-v2"
REPORTING_POLICY_VERSION = "i06-safe-subset-a05-pending-v1"
TERMINAL_BATCH_STATUSES = frozenset(
    {
        BatchStatus.COMPLETED,
        BatchStatus.COMPLETED_WITH_REVIEW,
    }
)
TERMINAL_INVOICE_STATUSES = frozenset(
    {
        InvoiceStatus.READY,
        InvoiceStatus.NEEDS_MANUAL_REVIEW,
        InvoiceStatus.FAILED,
    }
)


class ReportSourceError(ValueError):
    """Persisted report inputs do not have complete, current-attempt provenance."""


@dataclass(frozen=True, slots=True)
class ReportSource:
    source_fingerprint: str
    ready_invoice_count: int
    open_finding_count: int
    accepted_finding_count: int
    duplicate_finding_count: int
    unattributed_finding_count: int
    manual_review_invoice_count: int
    failed_invoice_count: int


def _supplier_display_name(invoice: Invoice) -> str | None:
    extracted = invoice.extracted_data_json
    if not isinstance(extracted, dict):
        return None
    candidate = extracted.get("candidate")
    supplier = candidate.get("supplier") if isinstance(candidate, dict) else None
    name = supplier.get("name") if isinstance(supplier, dict) else None
    return name if isinstance(name, str) and name.strip() else None


def _recommendation_payload(run: AgentRun) -> dict[str, Any] | None:
    """Return only a structurally complete checked result; malformed rows fail closed."""
    if (
        run.recommendation_verified is not True
        or run.status is not AgentRunStatus.SUCCEEDED
        or not run.action
        or not run.template_id
        or not run.guard_version
        or not run.recommendation_en
        or not run.recommendation_ar
        or run.report_treatment not in {"supplier_note", "duplicate_summary", "exclude"}
        or not isinstance(run.fact_refs_json, list)
        or not run.fact_refs_json
    ):
        return None

    refs: list[dict[str, str]] = []
    for value in run.fact_refs_json:
        if (
            not isinstance(value, dict)
            or set(value) != {"fact_id", "role"}
            or not isinstance(value.get("fact_id"), str)
            or not isinstance(value.get("role"), str)
            or not safe_id(value["fact_id"])
            or not safe_id(value["role"])
        ):
            return None
        refs.append({"fact_id": value["fact_id"], "role": value["role"]})

    return {
        "id": str(run.id),
        "action": run.action,
        "template_id": run.template_id,
        "guard_version": run.guard_version,
        "report_treatment": run.report_treatment,
        "fact_refs": refs,
        "en": run.recommendation_en,
        "ar": run.recommendation_ar,
    }


def build_report_source(session: Session, batch: Batch) -> ReportSource:
    """Read report inputs within one batch/client and fingerprint canonical facts."""
    if batch.status not in TERMINAL_BATCH_STATUSES:
        raise ReportSourceError("Batch is not terminal")

    invoices = list(
        session.scalars(
            select(Invoice)
            .where(Invoice.batch_id == batch.id, Invoice.deleted_at.is_(None))
            .order_by(Invoice.id)
        )
    )
    if any(invoice.status not in TERMINAL_INVOICE_STATUSES for invoice in invoices):
        raise ReportSourceError("A batch invoice is not terminal")

    ready_count = 0
    manual_review_count = 0
    failed_count = 0
    open_count = 0
    accepted_count = 0
    duplicate_count = 0
    unattributed_count = 0
    invoice_material: list[dict[str, Any]] = []

    for invoice in invoices:
        attempt: ProcessingAttempt | None = None
        if invoice.current_attempt_id is not None:
            attempt = session.scalar(
                select(ProcessingAttempt).where(
                    ProcessingAttempt.id == invoice.current_attempt_id,
                    ProcessingAttempt.invoice_id == invoice.id,
                )
            )
        if invoice.status is InvoiceStatus.READY:
            if attempt is None or attempt.status is not ProcessingAttemptStatus.SUCCEEDED:
                raise ReportSourceError("Ready invoice has no successful current attempt")
            ready_count += 1
        elif invoice.status is InvoiceStatus.NEEDS_MANUAL_REVIEW:
            manual_review_count += 1
        elif invoice.status is InvoiceStatus.FAILED:
            failed_count += 1

        current_findings: list[InvoiceFinding] = []
        unattributed_findings: list[InvoiceFinding] = []
        if invoice.status is InvoiceStatus.READY and attempt is not None:
            current_findings = list(
                session.scalars(
                    select(InvoiceFinding)
                    .where(
                        InvoiceFinding.invoice_id == invoice.id,
                        InvoiceFinding.attempt_id == attempt.id,
                    )
                    .order_by(InvoiceFinding.id)
                )
            )
            unattributed_findings = list(
                session.scalars(
                    select(InvoiceFinding)
                    .where(
                        InvoiceFinding.invoice_id == invoice.id,
                        InvoiceFinding.attempt_id.is_(None),
                    )
                    .order_by(InvoiceFinding.id)
                )
            )
            unattributed_count += len(unattributed_findings)

        finding_material: list[dict[str, Any]] = []
        verified_runs: dict[UUID, dict[str, Any]] = {}
        if current_findings and attempt is not None:
            finding_ids = [finding.id for finding in current_findings]
            runs = list(
                session.scalars(
                    select(AgentRun)
                    .where(
                        AgentRun.invoice_id == invoice.id,
                        AgentRun.attempt_id == attempt.id,
                        AgentRun.finding_id.in_(finding_ids),
                        AgentRun.recommendation_verified.is_(True),
                    )
                    .order_by(AgentRun.finding_id, AgentRun.id)
                )
            )
            for run in runs:
                payload = _recommendation_payload(run)
                if payload is not None and run.finding_id is not None:
                    verified_runs[run.finding_id] = payload

        if invoice.status is InvoiceStatus.READY:
            for finding in current_findings:
                if finding.status is FindingStatus.OPEN:
                    open_count += 1
                    if finding.rule_id == "R4_POSSIBLE_DUPLICATE":
                        duplicate_count += 1
                elif finding.status is FindingStatus.ACCEPTED:
                    accepted_count += 1

                finding_material.append(
                    {
                        "id": str(finding.id),
                        "attempt_id": str(finding.attempt_id),
                        "rule_id": finding.rule_id,
                        "severity": finding.severity.value,
                        "status": finding.status.value,
                        "field_key": finding.field_key,
                        "message_template_id": finding.message_template_id,
                        "source_ref": finding.source_ref,
                        "ruleset_version": finding.ruleset_version,
                        "evidence": finding.evidence_json,
                        "recommendation": verified_runs.get(finding.id),
                    }
                )

        invoice_material.append(
            {
                "id": str(invoice.id),
                "current_attempt_id": str(invoice.current_attempt_id)
                if invoice.current_attempt_id is not None
                else None,
                "attempt_status": attempt.status.value if attempt is not None else None,
                "status": invoice.status.value,
                "supplier_key": invoice.supplier_key,
                "supplier_display_name": _supplier_display_name(invoice),
                "unattributed_findings": [
                    {
                        "id": str(finding.id),
                        "rule_id": finding.rule_id,
                        "severity": finding.severity.value,
                        "status": finding.status.value,
                    }
                    for finding in unattributed_findings
                ],
                "findings": finding_material,
            }
        )

    if ready_count == 0:
        raise ReportSourceError("A batch report requires a ready invoice")

    canonical = json.dumps(
        {
            "schema": "saqr-report-source-v1",
            "batch_id": str(batch.id),
            "client_id": str(batch.client_id),
            "batch_status": batch.status.value,
            "policy_version": REPORTING_POLICY_VERSION,
            "template_id": REPORT_TEMPLATE_ID,
            "invoices": invoice_material,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return ReportSource(
        source_fingerprint=hashlib.sha256(canonical).hexdigest(),
        ready_invoice_count=ready_count,
        open_finding_count=open_count,
        accepted_finding_count=accepted_count,
        duplicate_finding_count=duplicate_count,
        unattributed_finding_count=unattributed_count,
        manual_review_invoice_count=manual_review_count,
        failed_invoice_count=failed_count,
    )


def render_client_summary(source: ReportSource, language: ReportLanguage) -> str:
    """Render equivalent factual summaries from server-owned integer counts only."""
    if language is ReportLanguage.AR:
        return "\n".join(
            (
                "ملخص مراجعة ضريبة القيمة المضافة",
                f"الفواتير الجاهزة المشمولة: {source.ready_invoice_count}",
                f"الملاحظات المفتوحة على الفواتير الجاهزة: {source.open_finding_count}",
                f"الملاحظات المقبولة المستبعدة: {source.accepted_finding_count}",
                f"ملاحظات التكرار المحتمل المستبعدة من متابعة الموردين: "
                f"{source.duplicate_finding_count}",
                f"الملاحظات المستبعدة لعدم توفر محاولة المعالجة: "
                f"{source.unattributed_finding_count}",
                f"فواتير المراجعة اليدوية المستبعدة: {source.manual_review_invoice_count}",
                f"الفواتير التي تعذر إكمال معالجتها والمستبعدة: {source.failed_invoice_count}",
                "لا تتضمن هذه النسخة رسائل جاهزة لمتابعة الموردين.",
            )
        )
    return "\n".join(
        (
            "VAT review summary",
            f"Ready invoices included: {source.ready_invoice_count}",
            f"Open findings on ready invoices: {source.open_finding_count}",
            f"Accepted findings excluded: {source.accepted_finding_count}",
            f"Potential duplicate findings excluded from supplier follow-up: "
            f"{source.duplicate_finding_count}",
            f"Findings without attempt provenance excluded: {source.unattributed_finding_count}",
            f"Manual-review invoices excluded: {source.manual_review_invoice_count}",
            f"Failed invoices excluded: {source.failed_invoice_count}",
            "No forward-ready supplier notes are included in this report.",
        )
    )
