"""Attempt-owned invoice processing, bounded dispatch and deterministic demo orchestration.

The lifespan dispatcher is an in-process, bounded MVP worker pool, not a durable external
queue. Each worker receives only resource IDs, opens its own SQLAlchemy sessions for short DB
transactions, and rechecks current-attempt ownership before persisting provider output.
"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent.investigator import CheckedInvestigation
from app.core.config import get_settings
from app.db.session import get_sessionmaker
from app.integrations.llm_provider import LLMAdapter, LLMError, LLMTransport, VisionPage
from app.integrations.ocr_tesseract import OCRReader, TesseractOCR
from app.integrations.openai_compatible import OpenAICompatibleTransport
from app.integrations.openai_responses import OpenAIResponsesTransport
from app.models.batch import Batch
from app.models.client import Client
from app.models.enums import (
    BatchStatus,
    FindingStatus,
    InvoiceStatus,
    ProcessingAttemptStatus,
    Severity,
)
from app.models.finding import InvoiceFinding
from app.models.invoice import CheckRecord, Invoice, InvoicePage, ProcessingAttempt
from app.rules.duplicate import InvoiceIdentity
from app.rules.engine import collect_findings, evaluate_invoice
from app.rules.ruleset import Ruleset, load_ruleset
from app.rules.types import InvoiceFacts
from app.schemas.agent import FindingContext
from app.schemas.extraction import InvoiceExtraction
from app.schemas.source_evidence import ReceiptTotalsRead
from app.services.canonical_pages import PageLimits
from app.services.demo_fixtures import (
    DEMO_SEED_VERSION,
    DemoExtractionTransport,
    DemoOCRReader,
)
from app.services.extraction import ExtractionResult, ExtractionService
from app.services.extraction_reliability import (
    ReliabilityAssessment,
    ReliabilityBudget,
    ReliableExtractionResult,
    RetryOutcome,
    read_reliably,
)
from app.services.field_alignment import FieldBox
from app.services.investigator_persistence import (
    CheckedInvestigatorRuntime,
    InvestigationTarget,
    current_investigation_targets,
    persist_checked_investigation,
    persist_failed_investigation,
)
from app.services.investigator_runtime import build_default_investigator_runtime
from app.services.normalization import supplier_key as normalize_supplier_key
from app.services.private_storage import PrivateFileStorage
from app.services.risk import (
    FindingState,
    RiskInvoice,
    compute_vat_at_risk,
    derive_risk_level,
)
from app.services.rule_facts import project_rule_facts

logger = logging.getLogger(__name__)
_dispatcher_wakeup: asyncio.Event | None = None
_dispatcher_loop: asyncio.AbstractEventLoop | None = None

TERMINAL_INVOICE_STATUSES = frozenset({
    InvoiceStatus.READY,
    InvoiceStatus.NEEDS_MANUAL_REVIEW,
    InvoiceStatus.FAILED,
})


def receipt_totals_for(invoice: Invoice) -> ReceiptTotalsRead | None:
    """Return only a validated receipt summary owned by the invoice's current attempt."""
    if (
        invoice.status is not InvoiceStatus.NEEDS_MANUAL_REVIEW
        or invoice.current_attempt_id is None
    ):
        return None
    root = invoice.extracted_data_json or {}
    processing = root.get("processing")
    if not isinstance(processing, dict) or processing.get("attempt_id") != str(
        invoice.current_attempt_id
    ):
        return None
    candidate = root.get("candidate")
    if not isinstance(candidate, dict) or candidate.get("currency") != "AED":
        return None
    if any(
        type(candidate.get(key)) is not int
        for key in ("subtotal_fils", "total_vat_fils", "grand_total_fils")
    ):
        return None
    try:
        totals = ReceiptTotalsRead.model_validate(processing.get("receipt_totals"), strict=True)
        expected = ReceiptTotalsRead.compare(
            candidate["subtotal_fils"], candidate["total_vat_fils"],
            candidate["grand_total_fils"], totals.rate_bps,
        )
    except (KeyError, TypeError, ValueError):
        return None
    if totals != expected:
        return None
    return totals
RETRYABLE_ERROR_CODES = frozenset({
    "PROVIDER_TIMEOUT",
    "PROVIDER_UNAVAILABLE",
    "RATE_LIMITED",
    "EXECUTION_BUDGET_EXHAUSTED",
    "PROCESSING_STALE",
    "SOURCE_FILE_UNAVAILABLE",
})


def utcnow() -> datetime:
    return datetime.now(UTC)


def derive_batch_status(statuses: list[InvoiceStatus]) -> BatchStatus:
    """Derive batch lifecycle from invoice states; empty batches remain CREATED."""
    if not statuses:
        return BatchStatus.CREATED
    if any(status not in TERMINAL_INVOICE_STATUSES for status in statuses):
        return BatchStatus.PROCESSING
    if all(status is InvoiceStatus.FAILED for status in statuses):
        return BatchStatus.FAILED
    if any(
        status in {InvoiceStatus.NEEDS_MANUAL_REVIEW, InvoiceStatus.FAILED}
        for status in statuses
    ):
        return BatchStatus.COMPLETED_WITH_REVIEW
    return BatchStatus.COMPLETED


def is_retryable_error(error_code: str | None) -> bool:
    return error_code in RETRYABLE_ERROR_CODES


def is_invoice_retryable(invoice: Invoice, attempt: ProcessingAttempt | None) -> bool:
    """True only when the invoice's current attempt failed with a transient error."""
    return (
        attempt is not None
        and invoice.status is InvoiceStatus.FAILED
        and invoice.current_attempt_id is not None
        and attempt.id == invoice.current_attempt_id
        and attempt.invoice_id == invoice.id
        and attempt.status is ProcessingAttemptStatus.FAILED
        and is_retryable_error(attempt.error_code)
    )


def queue_invoice_attempt(
    session: Session,
    invoice: Invoice,
    *,
    retry_of: ProcessingAttempt | None = None,
) -> ProcessingAttempt:
    """Create and attach the next queued attempt inside the caller's transaction."""
    latest_number = session.scalar(
        select(func.max(ProcessingAttempt.attempt_number)).where(
            ProcessingAttempt.invoice_id == invoice.id
        )
    ) or 0
    attempt = ProcessingAttempt(
        invoice_id=invoice.id,
        attempt_number=latest_number + 1,
        status=ProcessingAttemptStatus.QUEUED,
        retry_of_id=retry_of.id if retry_of is not None else None,
    )
    session.add(attempt)
    session.flush()
    invoice.current_attempt_id = attempt.id
    invoice.status = InvoiceStatus.UPLOADED
    return attempt


def queue_invoice_reprocessing(session: Session, invoice: Invoice) -> ProcessingAttempt:
    """Supersede the current result and queue a fresh pass after new supporting evidence."""
    previous: ProcessingAttempt | None = None
    if invoice.current_attempt_id is not None:
        previous = session.scalar(
            select(ProcessingAttempt)
            .where(ProcessingAttempt.id == invoice.current_attempt_id)
            .with_for_update()
        )
        if previous is not None and previous.status is not ProcessingAttemptStatus.SUPERSEDED:
            previous.status = ProcessingAttemptStatus.SUPERSEDED
            previous.finished_at = previous.finished_at or utcnow()

    attempt = queue_invoice_attempt(session, invoice, retry_of=previous)
    batch = session.scalar(select(Batch).where(Batch.id == invoice.batch_id).with_for_update())
    if batch is not None:
        batch.status = BatchStatus.PROCESSING
        batch.completed_at = None
    return attempt


def _get_ruleset() -> Ruleset:
    settings = get_settings()
    path = Path(settings.ruleset_path)
    if not path.is_absolute() and not path.is_file():
        path = Path(__file__).resolve().parents[2] / path
    return load_ruleset(path)


def _build_adapters(*, is_demo: bool) -> tuple[ExtractionService, OCRReader]:
    settings = get_settings()
    if is_demo:
        adapter = LLMAdapter(
            "saqr-demo",
            "saqr-demo-fixture-v1",
            DemoExtractionTransport(),
        )
        return ExtractionService(adapter), DemoOCRReader()

    provider = settings.llm_provider.strip().lower()
    if provider not in ("openai", "openai_compatible"):
        # Do not silently turn a real customer upload into synthetic/mock extraction.
        raise LLMError("PROVIDER_UNAVAILABLE")
    if not settings.llm_model.strip():
        raise LLMError("PROVIDER_UNAVAILABLE")
    if provider == "openai":
        if not settings.llm_api_key.strip():
            raise LLMError("PROVIDER_UNAVAILABLE")
        transport: LLMTransport = OpenAIResponsesTransport(settings.llm_api_key)
    else:
        if not settings.llm_base_url.strip():
            raise LLMError("PROVIDER_UNAVAILABLE")
        try:
            transport = OpenAICompatibleTransport(
                settings.llm_base_url, settings.llm_api_key or None
            )
        except ValueError:
            raise LLMError("PROVIDER_UNAVAILABLE") from None
    adapter = LLMAdapter(provider, settings.llm_model, transport)
    if settings.ocr_engine.strip().lower() != "tesseract":
        raise LLMError("PROVIDER_UNAVAILABLE")
    return ExtractionService(adapter), TesseractOCR(settings.tesseract_langs)


def _begin_attempt(invoice_id: UUID, attempt_id: UUID) -> tuple[UUID, str | None] | None:
    with get_sessionmaker()() as session, session.begin():
        invoice = session.scalar(
            select(Invoice).where(Invoice.id == invoice_id).with_for_update()
        )
        attempt = session.scalar(
            select(ProcessingAttempt).where(ProcessingAttempt.id == attempt_id).with_for_update()
        )
        if (
            invoice is None
            or attempt is None
            or invoice.current_attempt_id != attempt.id
            or attempt.invoice_id != invoice.id
            or attempt.status is not ProcessingAttemptStatus.QUEUED
            or invoice.deleted_at is not None
        ):
            return None
        batch = session.get(Batch, invoice.batch_id)
        if batch is None:
            return None
        now = utcnow()
        attempt.status = ProcessingAttemptStatus.RUNNING
        attempt.started_at = now
        attempt.heartbeat_at = now
        attempt.finished_at = None
        attempt.error_code = None
        invoice.status = InvoiceStatus.EXTRACTING
        return invoice.batch_id, batch.demo_seed_version


def _load_source(
    invoice_id: UUID,
) -> tuple[UUID, str | None, tuple[VisionPage, ...], tuple[str, ...], UUID]:
    settings = get_settings()
    with get_sessionmaker()() as session:
        invoice = session.get(Invoice, invoice_id)
        if invoice is None or invoice.deleted_at is not None:
            raise ValueError("SOURCE_FILE_UNAVAILABLE")
        batch = session.get(Batch, invoice.batch_id)
        if batch is None:
            raise ValueError("SOURCE_FILE_UNAVAILABLE")
        page_rows = list(
            session.scalars(
                select(InvoicePage)
                .where(InvoicePage.invoice_id == invoice_id)
                .order_by(InvoicePage.page_index)
            )
        )
        check_kinds = tuple(
            session.scalars(
                select(CheckRecord.document_kind).where(CheckRecord.invoice_id == invoice_id)
            )
        )
        client_id = batch.client_id
        batch_id = batch.id
        demo_seed_version = batch.demo_seed_version

    if not page_rows:
        raise ValueError("SOURCE_FILE_UNAVAILABLE")
    storage = PrivateFileStorage(settings.upload_dir)
    pages: list[VisionPage] = []
    try:
        for page in page_rows:
            path = storage.path_for_key(page.file_key)
            content = path.read_bytes()
            pages.append(
                VisionPage(
                    index=page.page_index,
                    mime_type=cast(Any, page.mime_type),
                    content=content,
                    width_px=page.width_px,
                    height_px=page.height_px,
                )
            )
    except (OSError, ValueError):
        raise ValueError("SOURCE_FILE_UNAVAILABLE") from None
    return batch_id, demo_seed_version, tuple(pages), check_kinds, client_id


def _heartbeat(invoice_id: UUID, attempt_id: UUID) -> bool:
    # Every worker path locks Invoice before ProcessingAttempt to keep one lock order.
    with get_sessionmaker()() as session, session.begin():
        invoice = session.scalar(
            select(Invoice).where(Invoice.id == invoice_id).with_for_update()
        )
        attempt = session.scalar(
            select(ProcessingAttempt).where(ProcessingAttempt.id == attempt_id).with_for_update()
        )
        if (
            invoice is None
            or invoice.deleted_at is not None
            or invoice.current_attempt_id != attempt_id
            or attempt is None
            or attempt.status is not ProcessingAttemptStatus.RUNNING
        ):
            return False
        attempt.heartbeat_at = utcnow()
        return True


async def _heartbeat_loop(invoice_id: UUID, attempt_id: UUID, stop: asyncio.Event) -> None:
    interval = get_settings().processing_heartbeat_seconds
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
            return
        except TimeoutError:
            try:
                if not await asyncio.to_thread(_heartbeat, invoice_id, attempt_id):
                    return
            except Exception as exc:
                logger.warning(
                    "invoice_processing_heartbeat_failed invoice_id=%s attempt_id=%s error_type=%s",
                    invoice_id,
                    attempt_id,
                    type(exc).__name__,
                )


def _set_stage(invoice_id: UUID, attempt_id: UUID, status: InvoiceStatus) -> bool:
    with get_sessionmaker()() as session, session.begin():
        invoice = session.scalar(
            select(Invoice).where(Invoice.id == invoice_id).with_for_update()
        )
        attempt = session.scalar(
            select(ProcessingAttempt).where(ProcessingAttempt.id == attempt_id).with_for_update()
        )
        if (
            invoice is None
            or attempt is None
            or invoice.deleted_at is not None
            or invoice.current_attempt_id != attempt_id
            or attempt.status is not ProcessingAttemptStatus.RUNNING
        ):
            return False
        invoice.status = status
        attempt.heartbeat_at = utcnow()
        return True


def _lock_client_processing(session: Session, client_id: UUID) -> None:
    """Serialize the R4 candidate snapshot and commit window for one client."""
    locked_id = session.scalar(
        select(Client.id).where(Client.id == client_id).with_for_update()
    )
    if locked_id is None:
        raise ValueError("CLIENT_NOT_FOUND")


def _load_retained_invoices(
    session: Session, *, invoice_id: UUID, client_id: UUID
) -> list[InvoiceIdentity]:
    """Load committed candidates inside the caller's client-locked transaction."""
    rows = list(
        session.scalars(
            select(Invoice)
            .join(Batch, Batch.id == Invoice.batch_id)
            .where(
                Batch.client_id == client_id,
                Invoice.id != invoice_id,
                Invoice.deleted_at.is_(None),
                Invoice.status.in_((InvoiceStatus.READY, InvoiceStatus.NEEDS_MANUAL_REVIEW)),
            )
        )
    )
    result: list[InvoiceIdentity] = []
    for row in rows:
        stored = row.extracted_data_json or {}
        processing = stored.get("processing", {})
        if (
            not isinstance(processing, dict)
            or processing.get("extraction_complete") is not True
        ):
            continue
        result.append(
            InvoiceIdentity(
                invoice_id=str(row.id),
                client_id=str(client_id),
                supplier_key=row.supplier_key,
                invoice_number=row.invoice_number,
                invoice_date=row.invoice_date,
                grand_total_fils=row.grand_total_fils,
                extraction_complete=True,
                deleted=row.deleted_at is not None,
                batch_id=str(row.batch_id),
            )
        )
    return result


def _extraction_complete(candidate: InvoiceExtraction, supplier: str | None) -> bool:
    # R4 completeness is deliberately explicit and conservative. It is separate from
    # A.03's R2 arithmetic-readiness gate and never inferred by the rule engine itself.
    warnings = getattr(candidate, "extraction_warnings", None)
    return bool(
        supplier
        and getattr(candidate, "currency", None) == "AED"
        and getattr(candidate, "invoice_number", None)
        and getattr(candidate, "invoice_date", None)
        and getattr(candidate, "grand_total_fils", None) is not None
        and isinstance(warnings, list)
        and not warnings
    )


def _box_payloads(boxes: tuple[FieldBox, ...], field_key: str) -> list[dict[str, object]]:
    aliases = {
        "totals.subtotal_fils": "subtotal_fils",
        "totals.total_vat_fils": "total_vat_fils",
        "totals.grand_total_fils": "grand_total_fils",
    }
    requested = aliases.get(field_key, field_key)
    return [asdict(box) for box in boxes if getattr(box, "field_key", None) == requested]


def _assessment_payload(assessment: ReliabilityAssessment) -> dict[str, object]:
    """Persist bounded OCR comparison metadata, never raw OCR words or provider text."""
    return {
        "policy_version": assessment.policy_version,
        "r2_ready": assessment.r2_ready,
        "fields": [
            {
                "field_key": item.field_key,
                "status": item.status,
                "confidence_pct": item.confidence_pct,
                "explicit_aed": item.explicit_aed,
                "box": asdict(item.box) if item.box is not None else None,
            }
            for item in assessment.fields
        ],
        "table_status": assessment.table.status,
    }


def _persist_success(
    *,
    invoice_id: UUID,
    attempt_id: UUID,
    batch_id: UUID,
    extraction: ExtractionResult,
    assessment: ReliabilityAssessment,
    retry_outcome: RetryOutcome,
    ruleset: Ruleset,
    facts: InvoiceFacts,
    subject: InvoiceIdentity,
    client_id: UUID,
    extraction_complete: bool,
    reliability_result: ReliableExtractionResult | None = None,
) -> bool:
    with get_sessionmaker()() as session, session.begin():
        # Take the client lock before invoice/attempt locks, so waiting on another
        # same-client commit does not block this worker's heartbeat updates.
        _lock_client_processing(session, client_id)
        invoice = session.scalar(
            select(Invoice).where(Invoice.id == invoice_id).with_for_update()
        )
        attempt = session.scalar(
            select(ProcessingAttempt).where(ProcessingAttempt.id == attempt_id).with_for_update()
        )
        if (
            invoice is None
            or attempt is None
            or invoice.deleted_at is not None
            or invoice.current_attempt_id != attempt_id
            or attempt.invoice_id != invoice_id
            or invoice.batch_id != batch_id
            or attempt.status is not ProcessingAttemptStatus.RUNNING
        ):
            # The worker was retried or recovered while the provider call was in flight.
            return False

        now = utcnow()
        stale_after = timedelta(seconds=get_settings().processing_stale_after_seconds)
        if attempt.heartbeat_at is None or attempt.heartbeat_at < now - stale_after:
            # The provider returned after this attempt stopped proving liveness. Even if a
            # separate recovery sweep has not run yet, stale output must not be committed.
            attempt.status = ProcessingAttemptStatus.FAILED
            attempt.error_code = "PROCESSING_STALE"
            attempt.heartbeat_at = now
            attempt.finished_at = now
            invoice.status = InvoiceStatus.FAILED
            _recompute_batch_rollup(session, batch_id)
            return False

        # Serialize the post-extraction R4 snapshot and commit per client. Provider/OCR
        # calls have already completed, so this transaction remains short.
        retained = _load_retained_invoices(
            session, invoice_id=invoice_id, client_id=client_id
        )
        findings = collect_findings(
            evaluate_invoice(
                facts,
                subject,
                retained,
                ruleset,
                r2_readiness=assessment,
            )
        )

        candidate = extraction.candidate
        invoice.extracted_data_json = {
            "candidate": candidate.model_dump(mode="json"),
            "processing": {
                "attempt_id": str(attempt.id),
                "attempt_number": attempt.attempt_number,
                "reliability_policy_version": assessment.policy_version,
                "r2_ready": assessment.r2_ready,
                "reliability_issues": [
                    {"field_key": issue.field_key, "reason": issue.reason}
                    for issue in assessment.issues
                ],
                "retry_outcome": retry_outcome,
                "source_evidence": (
                    {
                        "policy_version": assessment.policy_version,
                        "first_pass": _assessment_payload(
                            reliability_result.first_assessment
                        ),
                        "final_pass": _assessment_payload(assessment),
                        "ocr_error": reliability_result.ocr_error,
                        "admitted_model_calls": reliability_result.admitted_calls,
                        "retry_outcome": reliability_result.retry_outcome,
                    }
                    if reliability_result is not None
                    else None
                ),
                "ruleset_version": ruleset.version,
                "receipt_totals": (
                    assessment.receipt_totals.model_dump(mode="json")
                    if assessment.receipt_totals is not None
                    else None
                ),
                "extraction_complete": extraction_complete,
                "provider": extraction.metadata.provider,
                "model": extraction.metadata.actual_model or extraction.metadata.configured_model,
                "prompt_version": extraction.metadata.prompt_version,
                "schema_version": extraction.metadata.schema_version,
                "elapsed_ms": extraction.metadata.elapsed_ms,
            },
        }
        invoice.invoice_number = candidate.invoice_number
        invoice.invoice_date = candidate.invoice_date
        invoice.input_vat_fils = candidate.total_vat_fils
        invoice.grand_total_fils = candidate.grand_total_fils
        invoice.supplier_key = normalize_supplier_key(
            candidate.supplier.trn, candidate.supplier.name
        )

        existing = list(
            session.scalars(
                select(InvoiceFinding).where(
                    InvoiceFinding.invoice_id == invoice_id,
                    InvoiceFinding.attempt_id == attempt_id,
                )
            )
        )
        by_key = {(item.rule_id, item.field_key): item for item in existing}
        emitted_keys: set[tuple[str, str]] = set()
        effective_findings: list[FindingState] = []
        for finding in findings:
            key = (finding.rule_id, finding.field_key)
            emitted_keys.add(key)
            row = by_key.get(key)
            if row is None:
                row = InvoiceFinding(
                    invoice_id=invoice_id,
                    attempt_id=attempt_id,
                    rule_id=finding.rule_id,
                    field_key=finding.field_key,
                    status=FindingStatus.OPEN,
                    severity=Severity(finding.severity),
                    message=finding.message,
                    message_template_id=finding.message_template_id,
                    boxes_json=_box_payloads(assessment.boxes, finding.field_key),
                    evidence_json=finding.evidence,
                    source_ref=finding.source_ref,
                    ruleset_version=finding.ruleset_version,
                )
                session.add(row)
            else:
                row.severity = Severity(finding.severity)
                row.message = finding.message
                row.message_template_id = finding.message_template_id
                row.boxes_json = _box_payloads(assessment.boxes, finding.field_key)
                row.evidence_json = finding.evidence
                row.source_ref = finding.source_ref
                row.ruleset_version = finding.ruleset_version
                # Preserve any explicit user ACCEPTED action on an existing finding.
            effective_findings.append(
                FindingState(severity=str(row.severity), status=str(row.status))
            )

        # Remove obsolete OPEN rows on a deterministic rerun, but preserve accepted audit history.
        for row in existing:
            if (
                row.rule_id,
                row.field_key,
            ) not in emitted_keys and row.status is FindingStatus.OPEN:
                session.delete(row)

        risk_level = derive_risk_level(effective_findings)
        invoice.risk_level = Severity(risk_level) if risk_level else None
        invoice.status = (
            InvoiceStatus.READY if assessment.r2_ready else InvoiceStatus.NEEDS_MANUAL_REVIEW
        )
        attempt.status = ProcessingAttemptStatus.SUCCEEDED
        attempt.heartbeat_at = now
        attempt.finished_at = now
        attempt.error_code = None
        _recompute_batch_rollup(session, batch_id)
        return True


def _recompute_batch_rollup(session: Session, batch_id: UUID) -> None:
    batch = session.scalar(select(Batch).where(Batch.id == batch_id).with_for_update())
    if batch is None:
        return
    invoices = list(
        session.scalars(
            select(Invoice).where(
                Invoice.batch_id == batch_id,
                Invoice.deleted_at.is_(None),
            )
        )
    )
    findings = list(
        session.scalars(
            select(InvoiceFinding)
            .join(Invoice, Invoice.id == InvoiceFinding.invoice_id)
            .where(
                Invoice.batch_id == batch_id,
                Invoice.deleted_at.is_(None),
                InvoiceFinding.attempt_id == Invoice.current_attempt_id,
            )
        )
    )
    by_invoice: dict[UUID, list[FindingState]] = defaultdict(list)
    for finding in findings:
        by_invoice[finding.invoice_id].append(
            FindingState(severity=str(finding.severity), status=str(finding.status))
        )

    risk_inputs: list[RiskInvoice] = []
    for invoice in invoices:
        invoice_findings = by_invoice[invoice.id]
        derived = derive_risk_level(invoice_findings)
        invoice.risk_level = Severity(derived) if derived else None
        risk_inputs.append(
            RiskInvoice(
                status=str(invoice.status),
                input_vat_fils=invoice.input_vat_fils,
                findings=tuple(invoice_findings),
            )
        )

    vat_at_risk = compute_vat_at_risk(risk_inputs)
    batch.vat_at_risk_fils = vat_at_risk.vat_at_risk_fils
    batch.vat_at_risk_unquantified_invoice_count = vat_at_risk.unquantified_invoice_count
    statuses = [invoice.status for invoice in invoices]
    batch.status = derive_batch_status(statuses)
    batch.completed_at = (
        utcnow()
        if batch.status
        in {
            BatchStatus.COMPLETED,
            BatchStatus.COMPLETED_WITH_REVIEW,
            BatchStatus.FAILED,
        }
        else None
    )


def _mark_failed(invoice_id: UUID, attempt_id: UUID, error_code: str) -> None:
    with get_sessionmaker()() as session, session.begin():
        invoice = session.scalar(select(Invoice).where(Invoice.id == invoice_id).with_for_update())
        attempt = session.scalar(
            select(ProcessingAttempt).where(ProcessingAttempt.id == attempt_id).with_for_update()
        )
        if (
            invoice is None
            or attempt is None
            or invoice.deleted_at is not None
            or invoice.current_attempt_id != attempt_id
            or attempt.status is not ProcessingAttemptStatus.RUNNING
        ):
            return
        now = utcnow()
        attempt.status = ProcessingAttemptStatus.FAILED
        attempt.heartbeat_at = now
        attempt.finished_at = now
        attempt.error_code = error_code[:64]
        invoice.status = InvoiceStatus.FAILED
        _recompute_batch_rollup(session, invoice.batch_id)


def _load_investigation_targets(invoice_id: UUID, attempt_id: UUID) -> list[InvestigationTarget]:
    with get_sessionmaker()() as session:
        return current_investigation_targets(session, invoice_id=invoice_id, attempt_id=attempt_id)


def _persist_checked_result(
    *,
    target: InvestigationTarget,
    context: FindingContext,
    checked: CheckedInvestigation,
) -> None:
    with get_sessionmaker()() as session, session.begin():
        persist_checked_investigation(
            session,
            invoice_id=UUID(target.scope.invoice_id),
            attempt_id=target.attempt_id,
            finding_id=UUID(target.scope.finding_id),
            context=context,
            checked=checked,
        )


def _persist_investigation_failure(target: InvestigationTarget) -> None:
    with get_sessionmaker()() as session, session.begin():
        persist_failed_investigation(session, target=target)


async def _investigate_current_attempt(
    invoice_id: UUID,
    attempt_id: UUID,
    runtime: CheckedInvestigatorRuntime,
) -> None:
    """Run only through an explicitly injected guarded runtime; failures stay unverified."""
    targets = await asyncio.to_thread(_load_investigation_targets, invoice_id, attempt_id)
    for target in targets:
        try:
            context, checked = await runtime.run_checked(
                scope=target.scope,
                attempt_id=target.attempt_id,
            )
            await asyncio.to_thread(
                _persist_checked_result,
                target=target,
                context=context,
                checked=checked,
            )
        except Exception as exc:
            try:
                await asyncio.to_thread(_persist_investigation_failure, target)
            except Exception as persist_exc:
                logger.warning(
                    "investigator_failure_persist_failed invoice_id=%s attempt_id=%s error_type=%s",
                    invoice_id,
                    attempt_id,
                    type(persist_exc).__name__,
                )
            logger.info(
                "investigator_result_unavailable invoice_id=%s attempt_id=%s error_type=%s",
                invoice_id,
                attempt_id,
                type(exc).__name__,
            )


USE_CONFIGURED_RUNTIME: Any = object()


async def process_invoice_attempt(
    invoice_id: UUID,
    attempt_id: UUID,
    *,
    investigator_runtime: CheckedInvestigatorRuntime | None = USE_CONFIGURED_RUNTIME,
) -> None:
    """Worker entry point shared by every FastAPI dispatcher and the queued redispatcher.

    By default the Investigator runtime is resolved from settings (INVESTIGATOR_ENABLED plus a
    fully configured provider; never for the synthetic demo). Pass ``None`` to disable it or
    an explicit runtime to override. A disabled/unconfigured runtime leaves findings OPEN with
    no AgentRun and no fabricated recommendation.
    """
    try:
        # Opportunistically recover old work after process restarts/new dispatches; an
        # invoice-specific retry also runs the sweep before admitting its replacement.
        await asyncio.to_thread(recover_stale_attempts)
    except Exception as exc:
        logger.warning(
            "invoice_processing_recovery_sweep_failed invoice_id=%s error_type=%s",
            invoice_id,
            type(exc).__name__,
        )
    try:
        started = await asyncio.to_thread(_begin_attempt, invoice_id, attempt_id)
    except Exception as exc:
        logger.error(
            "invoice_processing_start_failed invoice_id=%s attempt_id=%s error_type=%s",
            invoice_id,
            attempt_id,
            type(exc).__name__,
        )
        return
    if started is None:
        return
    batch_id, demo_seed_version = started
    stop_heartbeat = asyncio.Event()
    heartbeat_task = asyncio.create_task(_heartbeat_loop(invoice_id, attempt_id, stop_heartbeat))
    try:
        batch_id, loaded_demo_version, pages, check_kinds, client_id = await asyncio.to_thread(
            _load_source, invoice_id
        )
        is_demo = (
            loaded_demo_version == DEMO_SEED_VERSION
            and demo_seed_version == DEMO_SEED_VERSION
        )
        extraction_service, ocr = _build_adapters(is_demo=is_demo)
        settings = get_settings()
        reliability = await read_reliably(
            extraction_service,
            ocr,
            pages,
            limits=PageLimits(
                max_pages=settings.max_upload_pages,
                max_pixels_per_page=20_000_000,
                max_total_bytes=settings.max_upload_bytes,
            ),
            budget=ReliabilityBudget(
                timeout_seconds=settings.processing_timeout_seconds,
                max_output_tokens_per_call=settings.processing_output_tokens_per_call,
                max_total_output_tokens=settings.processing_total_output_tokens,
            ),
            min_confidence=settings.processing_min_ocr_confidence,
        )
        if not await asyncio.to_thread(
            _set_stage, invoice_id, attempt_id, InvoiceStatus.VALIDATING
        ):
            return

        ruleset = _get_ruleset()
        candidate = reliability.extraction.candidate
        facts = project_rule_facts(
            candidate,
            ruleset,
            check_record_document_kinds=check_kinds,
        )
        supplier = normalize_supplier_key(candidate.supplier.trn, candidate.supplier.name)
        complete = _extraction_complete(candidate, supplier)
        subject = InvoiceIdentity(
            invoice_id=str(invoice_id),
            client_id=str(client_id),
            supplier_key=supplier,
            invoice_number=candidate.invoice_number,
            invoice_date=candidate.invoice_date,
            grand_total_fils=candidate.grand_total_fils,
            extraction_complete=complete,
            batch_id=str(batch_id),
        )
        if not await asyncio.to_thread(
            _set_stage, invoice_id, attempt_id, InvoiceStatus.CHECKING_RULES
        ):
            return
        persisted = await asyncio.to_thread(
            _persist_success,
            invoice_id=invoice_id,
            attempt_id=attempt_id,
            batch_id=batch_id,
            extraction=reliability.extraction,
            assessment=reliability.assessment,
            retry_outcome=reliability.retry_outcome,
            reliability_result=reliability,
            ruleset=ruleset,
            facts=facts,
            subject=subject,
            client_id=client_id,
            extraction_complete=complete,
        )
        runtime = investigator_runtime
        if runtime is USE_CONFIGURED_RUNTIME:
            runtime = build_default_investigator_runtime(settings, is_demo=is_demo)
        if persisted and runtime is not None:
            await _investigate_current_attempt(invoice_id, attempt_id, runtime)
    except LLMError as exc:
        await asyncio.to_thread(_mark_failed, invoice_id, attempt_id, exc.code)
        logger.info(
            "invoice_processing_failed invoice_id=%s attempt_id=%s error_code=%s",
            invoice_id,
            attempt_id,
            exc.code,
        )
    except ValueError as exc:
        code = str(exc) if str(exc) in RETRYABLE_ERROR_CODES else "INVALID_PROCESSING_INPUT"
        await asyncio.to_thread(_mark_failed, invoice_id, attempt_id, code)
        logger.info(
            "invoice_processing_failed invoice_id=%s attempt_id=%s error_code=%s",
            invoice_id,
            attempt_id,
            code,
        )
    except Exception as exc:  # Defensive boundary: do not leak source data or provider errors.
        await asyncio.to_thread(_mark_failed, invoice_id, attempt_id, "PROCESSING_INTERNAL_ERROR")
        logger.error(
            "invoice_processing_failed invoice_id=%s attempt_id=%s error_type=%s",
            invoice_id,
            attempt_id,
            type(exc).__name__,
        )
    finally:
        stop_heartbeat.set()
        heartbeat_task.cancel()
        try:
            await heartbeat_task
        except asyncio.CancelledError:
            pass


def find_stale_queued_attempts(
    *, now: datetime | None = None, limit: int | None = None
) -> list[tuple[UUID, UUID]]:
    """Return current QUEUED attempts, bounded to the worker slots available."""
    settings = get_settings()
    instant = now or utcnow()
    cutoff = instant - timedelta(seconds=settings.processing_queue_grace_seconds)
    statement = (
        select(ProcessingAttempt.invoice_id, ProcessingAttempt.id)
        .join(Invoice, Invoice.id == ProcessingAttempt.invoice_id)
        .where(
            ProcessingAttempt.status == ProcessingAttemptStatus.QUEUED,
            ProcessingAttempt.queued_at < cutoff,
            Invoice.current_attempt_id == ProcessingAttempt.id,
            Invoice.deleted_at.is_(None),
        )
        .order_by(ProcessingAttempt.queued_at, ProcessingAttempt.invoice_id)
    )
    if limit is not None:
        if limit <= 0:
            return []
        statement = statement.limit(limit)
    with get_sessionmaker()() as session:
        rows = session.execute(statement)
        return [(invoice_id, attempt_id) for invoice_id, attempt_id in rows]


async def _start_queued_attempts(
    queued: list[tuple[UUID, UUID]],
    in_flight: set[asyncio.Task[None]],
    *,
    max_concurrency: int,
) -> int:
    """Start at most the remaining worker slots; never create an unbounded task backlog."""
    slots = max(0, max_concurrency - len(in_flight))
    started = 0
    for invoice_id, attempt_id in queued[:slots]:
        task = asyncio.create_task(process_invoice_attempt(invoice_id, attempt_id))
        in_flight.add(task)
        task.add_done_callback(in_flight.discard)
        started += 1
    return started


def notify_queued_attempts() -> None:
    """Thread-safely wake the dispatcher after a request commits queued work."""
    wakeup = _dispatcher_wakeup
    loop = _dispatcher_loop
    if wakeup is None or loop is None or loop.is_closed():
        return
    try:
        loop.call_soon_threadsafe(wakeup.set)
    except RuntimeError:
        # Shutdown can close the loop after the closed check but before scheduling.
        logger.debug("queued_attempt_dispatcher_wakeup_skipped reason=loop_closed")


async def queued_attempt_dispatcher() -> None:
    """Recover and dispatch queued attempts through a small bounded in-process worker pool."""
    global _dispatcher_loop, _dispatcher_wakeup
    in_flight: set[asyncio.Task[None]] = set()
    wakeup = asyncio.Event()
    _dispatcher_loop = asyncio.get_running_loop()
    _dispatcher_wakeup = wakeup
    try:
        while True:
            settings = get_settings()
            slots = max(0, settings.processing_max_concurrency - len(in_flight))
            try:
                # Recovery runs even at capacity; the SELECT itself is limited to the free
                # slots so a large backlog cannot become an equally large asyncio task set.
                queued = await asyncio.to_thread(recover_and_find_stale_attempts, limit=slots)
                await _start_queued_attempts(
                    queued,
                    in_flight,
                    max_concurrency=settings.processing_max_concurrency,
                )
            except Exception as exc:
                logger.warning(
                    "queued_attempt_dispatch_failed error_type=%s", type(exc).__name__
                )
            try:
                await asyncio.wait_for(
                    wakeup.wait(), timeout=settings.processing_dispatch_interval_seconds
                )
            except TimeoutError:
                pass
            finally:
                wakeup.clear()
    finally:
        _dispatcher_wakeup = None
        _dispatcher_loop = None
        for task in in_flight:
            task.cancel()
        if in_flight:
            await asyncio.gather(*in_flight, return_exceptions=True)


def recover_stale_attempts(*, invoice_id: UUID | None = None, now: datetime | None = None) -> int:
    """Convert stale current RUNNING attempts into retryable failures, rejecting late output."""
    settings = get_settings()
    instant = now or utcnow()
    cutoff = instant - timedelta(seconds=settings.processing_stale_after_seconds)
    affected_batches: set[UUID] = set()
    recovered = 0
    with get_sessionmaker()() as session, session.begin():
        statement = select(ProcessingAttempt.invoice_id, ProcessingAttempt.id).where(
            ProcessingAttempt.status == ProcessingAttemptStatus.RUNNING,
            ProcessingAttempt.heartbeat_at.is_not(None),
            ProcessingAttempt.heartbeat_at < cutoff,
        )
        if invoice_id is not None:
            statement = statement.where(ProcessingAttempt.invoice_id == invoice_id)
        candidates = list(session.execute(statement.order_by(ProcessingAttempt.invoice_id)))
        for candidate_invoice_id, attempt_id in candidates:
            # Match the global worker lock order (invoice first, then attempt) and recheck
            # heartbeat/status after acquiring both rows; a concurrent heartbeat may win.
            invoice = session.scalar(
                select(Invoice)
                .where(Invoice.id == candidate_invoice_id)
                .with_for_update()
            )
            attempt = session.scalar(
                select(ProcessingAttempt)
                .where(ProcessingAttempt.id == attempt_id)
                .with_for_update()
            )
            if (
                attempt is None
                or attempt.status is not ProcessingAttemptStatus.RUNNING
                or attempt.heartbeat_at is None
                or attempt.heartbeat_at >= cutoff
            ):
                continue
            if invoice is None:
                attempt.status = ProcessingAttemptStatus.SUPERSEDED
                attempt.finished_at = instant
                continue
            if invoice.current_attempt_id == attempt.id and invoice.deleted_at is None:
                attempt.status = ProcessingAttemptStatus.FAILED
                attempt.error_code = "PROCESSING_STALE"
                invoice.status = InvoiceStatus.FAILED
                affected_batches.add(invoice.batch_id)
                recovered += 1
            else:
                attempt.status = ProcessingAttemptStatus.SUPERSEDED
            attempt.finished_at = instant
        for batch_id in affected_batches:
            _recompute_batch_rollup(session, batch_id)
    return recovered


def recover_and_find_stale_attempts(
    *, limit: int | None = None
) -> list[tuple[UUID, UUID]]:
    """Recover abandoned RUNNING work, then return old current QUEUED attempts.

    This runs on every dispatcher cycle so a restart does not leave stale attempts
    permanently RUNNING. Only the number of attempts that fit available worker slots is read.
    """
    recover_stale_attempts()
    return find_stale_queued_attempts(limit=limit)
