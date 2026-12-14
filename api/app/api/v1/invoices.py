"""Invoice page retrieval and separate R3 supporting-record uploads."""

from __future__ import annotations

import math
import uuid
from typing import Annotated, cast

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, UploadFile
from fastapi.responses import FileResponse
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.errors import (
    INTERNAL_ERROR,
    INVOICE_NOT_RETRYABLE,
    RESOURCE_NOT_FOUND,
    ApiError,
)
from app.db.session import get_session
from app.models.agent_run import AgentRun
from app.models.batch import Batch
from app.models.enums import (
    AgentRunStatus,
    BatchStatus,
    ProcessingAttemptStatus,
)
from app.models.finding import InvoiceFinding
from app.models.invoice import CheckRecord, Invoice, InvoicePage, ProcessingAttempt
from app.schemas.finding import FindingEvidenceRead, FindingRead, InvoiceBoxRead
from app.schemas.investigation import (
    InvestigationActionRead,
    InvestigationRead,
    InvestigationStatusRead,
    InvestigationToolCallRead,
    ToolNameRead,
    ToolOutcomeRead,
)
from app.schemas.invoice import InvoiceDetailRead, InvoicePageRead, PageMime, SaqrMood, SaqrRead
from app.schemas.processing import InvoiceRetryReceipt
from app.schemas.source_evidence import SourceEvidenceRead
from app.schemas.uploads import CheckRecordReceipt
from app.services.private_storage import PrivateFileStorage
from app.services.processing import (
    is_invoice_retryable,
    notify_queued_attempts,
    queue_invoice_attempt,
    queue_invoice_reprocessing,
    receipt_totals_for,
    recover_stale_attempts,
)
from app.services.upload_files import PreparedCheckRecordUpload, prepare_check_record_upload

router = APIRouter(tags=["invoices"])


_BOX_FIELD_ALIASES = {
    "totals.subtotal_fils": "subtotal_fils",
    "totals.total_vat_fils": "total_vat_fils",
    "totals.grand_total_fils": "grand_total_fils",
}

_EVIDENCE_LABELS: dict[str, dict[str, str]] = {
    "R1_REQUIRED_DETAILS": {
        "field_key": "Field",
        "field_state": "Extraction state",
    },
    "R2_VAT_ARITHMETIC": {
        "mismatch_field": "Compared field",
        "extracted_fils": "Extracted amount (fils)",
        "recomputed_fils": "Recomputed amount (fils)",
        "difference_fils": "Difference (fils)",
    },
    "R3_CHECK_RECORD": {
        "grand_total_fils": "Invoice total (fils)",
        "threshold_fils": "Configured threshold (fils)",
        "requires_record": "Supporting record required",
        "check_record_attached": "Accepted record attached",
    },
    # R4 evidence contains other invoice identifiers and match candidates. Keep it
    # out of this general invoice DTO until an explicitly authorized comparison view.
}


def _public_candidate(invoice: Invoice) -> dict[str, object] | None:
    stored = invoice.extracted_data_json
    if not isinstance(stored, dict):
        return None
    candidate = stored.get("candidate")
    return candidate if isinstance(candidate, dict) else None


def _public_source_evidence(
    invoice: Invoice, *, page_count: int,
) -> SourceEvidenceRead | None:
    """Return redacted OCR evidence only when it belongs to the current attempt."""
    stored = invoice.extracted_data_json
    if not isinstance(stored, dict) or invoice.current_attempt_id is None:
        return None
    processing = stored.get("processing")
    if (
        not isinstance(processing, dict)
        or processing.get("attempt_id") != str(invoice.current_attempt_id)
    ):
        return None
    raw = processing.get("source_evidence")
    if not isinstance(raw, dict):
        return None
    try:
        evidence = SourceEvidenceRead.model_validate(raw)
    except (ValidationError, TypeError, ValueError):
        return None
    for assessment in (evidence.first_pass, evidence.final_pass):
        for item in assessment.fields:
            if item.box is not None and item.box.page >= page_count:
                return None
    return evidence


def _public_evidence(finding: InvoiceFinding) -> list[FindingEvidenceRead]:
    stored = finding.evidence_json
    if not isinstance(stored, dict):
        return []
    labels = _EVIDENCE_LABELS.get(finding.rule_id, {})
    result: list[FindingEvidenceRead] = []
    for key, label in labels.items():
        value = stored.get(key)
        if isinstance(value, bool):
            rendered = "true" if value else "false"
        elif isinstance(value, (str, int)):
            rendered = str(value)
        else:
            continue
        if not rendered or len(rendered) > 500:
            continue
        result.append(FindingEvidenceRead(label=label, value=rendered))
    return result


def _public_boxes(
    finding: InvoiceFinding, *, page_count: int
) -> list[InvoiceBoxRead]:
    stored = finding.boxes_json
    if not isinstance(stored, list):
        return []
    requested_key = finding.field_key
    storage_key = _BOX_FIELD_ALIASES.get(requested_key, requested_key)
    result: list[InvoiceBoxRead] = []
    for item in stored:
        if not isinstance(item, dict):
            continue
        if item.get("field_key") not in (requested_key, storage_key):
            continue
        page = item.get("page")
        coords = (item.get("x"), item.get("y"), item.get("width"), item.get("height"))
        if not isinstance(page, int) or isinstance(page, bool) or not 0 <= page < page_count:
            continue
        if any(
            not isinstance(value, (int, float)) or isinstance(value, bool)
            for value in coords
        ):
            continue
        x, y, width, height = (
            float(cast(int | float, value)) for value in coords
        )
        if not all(math.isfinite(value) for value in (x, y, width, height)):
            continue
        if (
            x < 0 or y < 0 or width <= 0 or height <= 0
            or x > 1 or y > 1 or width > 1 or height > 1
            or x + width > 1 or y + height > 1
        ):
            continue
        confidence_value = item.get("confidence")
        confidence: float | None = None
        if isinstance(confidence_value, (int, float)) and not isinstance(
            confidence_value, bool
        ):
            parsed_confidence = float(confidence_value)
            if math.isfinite(parsed_confidence) and 0 <= parsed_confidence <= 1:
                confidence = parsed_confidence
        result.append(
            InvoiceBoxRead(
                field_key=requested_key,
                page=cast(int, page),
                x=x,
                y=y,
                width=width,
                height=height,
                confidence=confidence,
            )
        )
    return result


_INVESTIGATION_ACTIONS = {
    "REQUEST_CORRECTED_INVOICE",
    "REQUEST_MISSING_RECORD",
    "REVIEW_POSSIBLE_DUPLICATE",
    "VERIFY_SUPPLIER_DETAILS",
    "MANUAL_REVIEW",
    "NO_ACTION",
}
_INVESTIGATION_TOOLS = {
    "supplier_lookup",
    "similar_invoices",
    "rule_source_lookup",
    "vat_calculator",
}
_INVESTIGATION_OUTCOMES = {
    "found",
    "not_found",
    "unavailable",
    "rejected",
    "timeout",
    "failed",
    "interrupted",
}


def _public_investigation(run: AgentRun) -> InvestigationRead | None:
    """Project only a verified recommendation and redacted tool metadata.

    Model prompts, generated candidates, fact IDs, tool arguments/results, and provider
    payloads are intentionally never exposed through the invoice API.
    """
    verified_text = (
        run.status is AgentRunStatus.SUCCEEDED
        and run.recommendation_verified is True
        and isinstance(run.action, str)
        and run.action in _INVESTIGATION_ACTIONS
        and isinstance(run.recommendation_en, str)
        and bool(run.recommendation_en.strip())
        and len(run.recommendation_en.strip()) <= 500
        and isinstance(run.recommendation_ar, str)
        and bool(run.recommendation_ar.strip())
        and len(run.recommendation_ar.strip()) <= 500
        and isinstance(run.guard_version, str)
        and bool(run.guard_version.strip())
        and len(run.guard_version.strip()) <= 80
    )
    if verified_text:
        status = cast(InvestigationStatusRead, "VERIFIED")
        action = cast(InvestigationActionRead, run.action)
        recommendation_en = cast(str, run.recommendation_en).strip()
        recommendation_ar = cast(str, run.recommendation_ar).strip()
        guard_version = run.guard_version
    elif run.status is AgentRunStatus.FAILED:
        status = cast(InvestigationStatusRead, "FAILED")
        action = None
        recommendation_en = None
        recommendation_ar = None
        guard_version = None
    else:
        # A persisted candidate that did not pass every server guard is not public text.
        status = cast(InvestigationStatusRead, "MANUAL_REVIEW")
        action = None
        recommendation_en = None
        recommendation_ar = None
        guard_version = None

    tool_calls = []
    for call in run.tool_calls[:5]:
        tool_name = (
            call.tool_name if call.tool_name in _INVESTIGATION_TOOLS else "unknown"
        )
        outcome = call.status if call.status in _INVESTIGATION_OUTCOMES else "unavailable"
        tool_calls.append(
            InvestigationToolCallRead(
                tool=cast(ToolNameRead, tool_name),
                outcome=cast(ToolOutcomeRead, outcome),
                duration_ms=call.duration_ms if call.duration_ms is not None
                and call.duration_ms >= 0 else None,
            )
        )

    if run.finding_id is None:
        return None
    return InvestigationRead(
        finding_id=run.finding_id,
        status=status,
        recommendation_verified=verified_text,
        action=action,
        recommendation_en=recommendation_en,
        recommendation_ar=recommendation_ar,
        guard_version=guard_version,
        tool_calls=tool_calls,
    )


def _public_investigations(
    session: Session,
    invoice_id: uuid.UUID,
    current_attempt_id: uuid.UUID | None,
) -> list[InvestigationRead]:
    """Return audit results for this invoice's current attempt only."""
    if current_attempt_id is None:
        return []
    runs = session.scalars(
        select(AgentRun)
        .join(
            InvoiceFinding,
            (InvoiceFinding.id == AgentRun.finding_id)
            & (InvoiceFinding.invoice_id == AgentRun.invoice_id)
            & (InvoiceFinding.attempt_id == AgentRun.attempt_id),
        )
        .options(selectinload(AgentRun.tool_calls))
        .where(
            AgentRun.invoice_id == invoice_id,
            AgentRun.attempt_id == current_attempt_id,
            InvoiceFinding.invoice_id == invoice_id,
        )
        .order_by(AgentRun.created_at.asc(), AgentRun.finding_id.asc())
    )
    results = []
    for run in runs:
        public = _public_investigation(run)
        if public is not None:
            results.append(public)
    return results


def _public_saqr(
    session: Session,
    invoice_id: uuid.UUID,
    current_attempt_id: uuid.UUID | None,
) -> SaqrRead | None:
    # A verified line from a superseded attempt must never be exposed.
    if current_attempt_id is None:
        return None

    run = session.scalar(
        select(AgentRun)
        .where(
            AgentRun.invoice_id == invoice_id,
            AgentRun.attempt_id == current_attempt_id,
            AgentRun.finding_id.is_not(None),
            AgentRun.line_verified.is_(True),
            AgentRun.status == AgentRunStatus.SUCCEEDED,
        )
        .order_by(AgentRun.created_at.desc(), AgentRun.id.desc())
        .limit(1)
    )
    if (
        run is None
        or run.finding_id is None
        or run.line_verified is not True
        or run.status is not AgentRunStatus.SUCCEEDED
        or run.saqr_mood not in {"calm", "thinking", "suspicious", "alarmed"}
        or not isinstance(run.saqr_line, str)
        or not run.saqr_line.strip()
        or len(run.saqr_line.strip()) > 500
    ):
        return None
    return SaqrRead(
        mood=cast(SaqrMood, run.saqr_mood),
        line=run.saqr_line.strip(),
        line_verified=True,
        finding_id=run.finding_id,
    )


@router.get("/{invoice_id}", response_model=InvoiceDetailRead)
def get_invoice_detail(
    invoice_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
) -> InvoiceDetailRead:
    """Return extraction, deterministic findings and canonical page metadata only."""
    invoice = session.scalar(
        select(Invoice).where(Invoice.id == invoice_id, Invoice.deleted_at.is_(None))
    )
    if invoice is None:
        raise ApiError(RESOURCE_NOT_FOUND, "The requested invoice was not found.", 404)

    page_rows = list(
        session.scalars(
            select(InvoicePage)
            .where(InvoicePage.invoice_id == invoice_id)
            .order_by(InvoicePage.page_index.asc())
        )
    )
    pages = [
        InvoicePageRead(
            page_index=page.page_index,
            width_px=page.width_px,
            height_px=page.height_px,
            mime_type=cast(PageMime, page.mime_type),
        )
        for page in page_rows
    ]
    finding_rows = (
        list(
            session.scalars(
                select(InvoiceFinding)
                .where(
                    InvoiceFinding.invoice_id == invoice_id,
                    InvoiceFinding.attempt_id == invoice.current_attempt_id,
                )
                .order_by(InvoiceFinding.created_at.asc(), InvoiceFinding.id.asc())
            )
        )
        if invoice.current_attempt_id is not None
        else []
    )
    findings = [
        FindingRead(
            id=str(finding.id),
            rule_id=finding.rule_id,
            severity=finding.severity,
            status=finding.status,
            field_key=finding.field_key,
            message=finding.message,
            boxes=_public_boxes(finding, page_count=len(pages)),
            evidence=_public_evidence(finding),
            source_ref=finding.source_ref,
            ruleset_version=finding.ruleset_version,
        )
        for finding in finding_rows
    ]
    return InvoiceDetailRead(
        id=invoice.id,
        batch_id=invoice.batch_id,
        invoice_number=invoice.invoice_number,
        pages=pages,
        status=invoice.status,
        receipt_totals=receipt_totals_for(invoice),
        extraction=_public_candidate(invoice),
        findings=findings,
        investigations=_public_investigations(
            session, invoice_id, invoice.current_attempt_id
        ),
        source_evidence=_public_source_evidence(invoice, page_count=len(pages)),
        saqr=_public_saqr(session, invoice_id, invoice.current_attempt_id),
    )


@router.get("/{invoice_id}/pages/{page_index}")
def get_invoice_page(
    invoice_id: uuid.UUID,
    page_index: int,
    session: Annotated[Session, Depends(get_session)],
) -> FileResponse:
    """Stream one canonical page image; never expose its storage key or filesystem path."""
    if page_index < 0:
        raise ApiError(RESOURCE_NOT_FOUND, "The requested invoice page was not found.", 404)
    page = session.scalar(
        select(InvoicePage)
        .join(Invoice, Invoice.id == InvoicePage.invoice_id)
        .where(
            Invoice.id == invoice_id,
            Invoice.deleted_at.is_(None),
            InvoicePage.page_index == page_index,
        )
    )
    if page is None:
        raise ApiError(RESOURCE_NOT_FOUND, "The requested invoice page was not found.", 404)

    storage = PrivateFileStorage(get_settings().upload_dir)
    try:
        path = storage.path_for_key(page.file_key)
    except ValueError as exc:
        raise ApiError(INTERNAL_ERROR, "The stored page reference is invalid.", 500) from exc
    if not path.is_file():
        raise ApiError(INTERNAL_ERROR, "The stored invoice page is unavailable.", 500)
    return FileResponse(
        path=path,
        media_type=page.mime_type,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


_UPLOAD_SETTINGS = get_settings()
_MULTIPART_OVERHEAD_BYTES = 128 * 1024


@router.post(
    "/{invoice_id}/check-records",
    response_model=CheckRecordReceipt,
    status_code=201,
    max_body_size=_UPLOAD_SETTINGS.max_upload_bytes + _MULTIPART_OVERHEAD_BYTES,
    form_limits={"max_files": 1, "max_fields": 1, "max_part_size": 1024},
)
async def upload_check_record(
    invoice_id: uuid.UUID,
    file: Annotated[UploadFile, File(description="Supporting R3 check-record document")],
    document_kind: Annotated[str, Form(min_length=1, max_length=128)],
    session: Annotated[Session, Depends(get_session)],
    background_tasks: BackgroundTasks,
) -> CheckRecordReceipt:
    """Attach a separately uploaded supporting document; R3 later derives accepted-kind presence."""
    kind = document_kind.strip()
    if not kind:
        await file.close()
        raise ApiError("REQUEST_VALIDATION_FAILED", "document_kind must not be blank.", 422)

    settings = get_settings()
    storage = PrivateFileStorage(settings.upload_dir)
    prepared: PreparedCheckRecordUpload | None = None
    promoted = False
    try:
        prepared_upload = await prepare_check_record_upload(
            file,
            storage,
            max_bytes=settings.max_upload_bytes,
            max_pages=settings.max_upload_pages,
        )
        prepared = prepared_upload

        def persist_check_record() -> CheckRecordReceipt:
            nonlocal promoted
            with session.begin():
                invoice = session.scalar(
                    select(Invoice).where(Invoice.id == invoice_id).with_for_update()
                )
                if invoice is None or invoice.deleted_at is not None:
                    raise ApiError(
                        RESOURCE_NOT_FOUND, "The requested invoice was not found.", 404
                    )
                record = CheckRecord(
                    invoice_id=invoice_id,
                    file_key=prepared_upload.file_key,
                    filename=prepared_upload.filename,
                    mime_type=prepared_upload.mime_type,
                    page_count=prepared_upload.page_count,
                    document_kind=kind,
                )
                session.add(record)
                session.flush()
                storage.promote(prepared_upload.staged_path, prepared_upload.file_key)
                promoted = True
                # Keep refresh/serialization inside the transaction. If either fails,
                # the DB row rolls back and the promoted file is removed by the caller.
                queue_invoice_reprocessing(session, invoice)
                session.refresh(record)
                return CheckRecordReceipt.model_validate(record)

        receipt = await run_in_threadpool(persist_check_record)
        background_tasks.add_task(notify_queued_attempts)
        return receipt
    except ApiError:
        if promoted and prepared is not None:
            storage.remove_key(prepared.file_key)
        raise
    except Exception as exc:
        if promoted and prepared is not None:
            storage.remove_key(prepared.file_key)
        raise ApiError(INTERNAL_ERROR, "The supporting document could not be stored.", 500) from exc
    finally:
        if prepared is not None:
            storage.remove_stage(prepared.staged_path)
        await file.close()


@router.post(
    "/{invoice_id}/retry",
    response_model=InvoiceRetryReceipt,
    status_code=202,
)
def retry_invoice(
    invoice_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
    background_tasks: BackgroundTasks,
) -> InvoiceRetryReceipt:
    """Retry only a technically FAILED invoice, retaining its identity and page resources."""
    recover_stale_attempts(invoice_id=invoice_id)
    with session.begin():
        invoice = session.scalar(
            select(Invoice).where(Invoice.id == invoice_id).with_for_update()
        )
        if invoice is None or invoice.deleted_at is not None:
            raise ApiError(RESOURCE_NOT_FOUND, "The requested invoice was not found.", 404)
        previous = None
        if invoice.current_attempt_id is not None:
            previous = session.scalar(
                select(ProcessingAttempt)
                .where(ProcessingAttempt.id == invoice.current_attempt_id)
                .with_for_update()
            )
        if previous is None or not is_invoice_retryable(invoice, previous):
            raise ApiError(
                INVOICE_NOT_RETRYABLE,
                "The previous processing attempt is not eligible for retry.",
                409,
            )
        previous.status = ProcessingAttemptStatus.SUPERSEDED
        attempt = queue_invoice_attempt(session, invoice, retry_of=previous)
        batch = session.scalar(
            select(Batch).where(Batch.id == invoice.batch_id).with_for_update()
        )
        if batch is not None:
            batch.status = BatchStatus.PROCESSING
            batch.completed_at = None
        receipt = InvoiceRetryReceipt(
            id=invoice.id,
            status=invoice.status,
            attempt_id=attempt.id,
            attempt_number=attempt.attempt_number,
        )

    background_tasks.add_task(notify_queued_attempts)
    return receipt
