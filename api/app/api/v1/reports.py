"""Bilingual client reports and idempotent local-action events.

These endpoints are synthetic/demo-only until authentication and tenant authorization exist.
They never send messages to clients or suppliers.
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import (
    IDEMPOTENCY_KEY_REUSED,
    INTERNAL_ERROR,
    REPORT_EVENT_INVALID,
    REPORT_NOT_ELIGIBLE,
    REPORT_NOT_FOUND,
    REPORT_STALE,
    RESOURCE_NOT_FOUND,
    ApiError,
)
from app.db.session import get_session
from app.models.batch import Batch
from app.models.enums import (
    BatchStatus,
    IdempotencyStatus,
    InvoiceStatus,
    ReportEventType,
    ReportLanguage,
    ReportStatus,
)
from app.models.idempotency import IdempotencyRecord
from app.models.invoice import Invoice
from app.models.report import ClientReport, ReportStatusEvent
from app.schemas.client_report import (
    ClientReportRead,
    ReportEventCreate,
    ReportEventRead,
    ReportGenerateRequest,
    ReportLocale,
)
from app.services.report_builder import (
    REPORT_TEMPLATE_ID,
    TERMINAL_INVOICE_STATUSES,
    ReportSource,
    ReportSourceError,
    build_report_source,
    render_client_summary,
)

router = APIRouter(tags=["reports"])
_REPORT_EVENT_OPERATION = "report_event"
_MAX_IDEMPOTENCY_KEY_LENGTH = 256


def _db_language(language: ReportLocale) -> ReportLanguage:
    return ReportLanguage.EN if language is ReportLocale.EN else ReportLanguage.AR


def _require_report_eligible_batch(session: Session, batch: Batch) -> None:
    """Reject report access while the batch is processing or has no ready invoices."""
    invoices = list(
        session.scalars(
            select(Invoice).where(
                Invoice.batch_id == batch.id,
                Invoice.deleted_at.is_(None),
            )
        )
    )
    ready_count = sum(invoice.status is InvoiceStatus.READY for invoice in invoices)
    has_nonterminal_invoice = any(
        invoice.status not in TERMINAL_INVOICE_STATUSES for invoice in invoices
    )
    if (
        batch.status not in (BatchStatus.COMPLETED, BatchStatus.COMPLETED_WITH_REVIEW)
        or ready_count == 0
        or has_nonterminal_invoice
    ):
        raise ApiError(
            REPORT_NOT_ELIGIBLE,
            "A client report is available only after the batch is terminal and has "
            "at least one ready invoice.",
            409,
        )


def _report_source(session: Session, batch: Batch) -> ReportSource:
    try:
        return build_report_source(session, batch)
    except ReportSourceError as exc:
        raise ApiError(
            REPORT_NOT_ELIGIBLE,
            "The current batch results do not have complete report provenance.",
            409,
        ) from exc


def _read_report(
    report: ClientReport,
    batch: Batch,
    source: ReportSource,
) -> ClientReportRead:
    """Return only the matching current version; legacy notes fail closed."""
    if not report.is_current:
        raise ApiError(REPORT_STALE, "This report version is no longer current.", 409)
    if report.source_fingerprint != source.source_fingerprint:
        raise ApiError(REPORT_STALE, "Batch results changed; generate the current report.", 409)
    language = ReportLocale.EN if report.language is ReportLanguage.EN else ReportLocale.AR
    return ClientReportRead(
        id=report.id,
        batch_id=report.batch_id,
        client_id=batch.client_id,
        is_demo=batch.demo_seed_version is not None,
        language=language,
        version=report.version,
        source_fingerprint=report.source_fingerprint,
        is_current=True,
        body=report.body,
        status=report.status,
        supplier_notes=[],
    )


@router.get(
    "/batches/{batch_id}/report",
    response_model=ClientReportRead,
    response_model_exclude_none=True,
)
def get_client_report(
    batch_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
    language: Annotated[ReportLocale, Query()] = ReportLocale.EN,
) -> ClientReportRead:
    """Retrieve only the current version matching the terminal batch source."""
    batch = session.get(Batch, batch_id)
    if batch is None:
        raise ApiError(RESOURCE_NOT_FOUND, "The requested batch was not found.", 404)
    _require_report_eligible_batch(session, batch)

    source = _report_source(session, batch)
    report = session.scalar(
        select(ClientReport).where(
            ClientReport.batch_id == batch_id,
            ClientReport.language == _db_language(language),
            ClientReport.is_current.is_(True),
        )
    )
    if report is None:
        raise ApiError(REPORT_NOT_FOUND, "The requested report was not found.", 404)
    return _read_report(report, batch, source)


@router.post(
    "/batches/{batch_id}/report/generate",
    response_model=ClientReportRead,
    response_model_exclude_none=True,
    status_code=status.HTTP_201_CREATED,
)
def generate_client_report(
    batch_id: uuid.UUID,
    payload: ReportGenerateRequest,
    session: Annotated[Session, Depends(get_session)],
) -> ClientReportRead:
    """Create a new immutable version when the current report source has changed."""
    with session.begin():
        batch = session.scalar(select(Batch).where(Batch.id == batch_id).with_for_update())
        if batch is None:
            raise ApiError(RESOURCE_NOT_FOUND, "The requested batch was not found.", 404)

        _require_report_eligible_batch(session, batch)
        source = _report_source(session, batch)

        language = _db_language(payload.language)
        existing = session.scalar(
            select(ClientReport).where(
                ClientReport.batch_id == batch_id,
                ClientReport.language == language,
                ClientReport.is_current.is_(True),
            )
        )
        if existing is not None and existing.source_fingerprint == source.source_fingerprint:
            return _read_report(existing, batch, source)
        if existing is not None:
            existing.is_current = False
            session.flush()

        latest_version = (
            session.scalar(
                select(func.max(ClientReport.version)).where(
                    ClientReport.batch_id == batch_id,
                    ClientReport.language == language,
                )
            )
            or 0
        )

        report = ClientReport(
            batch_id=batch.id,
            language=language,
            version=latest_version + 1,
            is_current=True,
            source_fingerprint=source.source_fingerprint,
            body=render_client_summary(source, language),
            status=ReportStatus.DRAFT,
            template_id=REPORT_TEMPLATE_ID,
        )
        session.add(report)
        session.flush()
        return _read_report(report, batch, source)


def _event_status(session: Session, report: ClientReport) -> str:
    """Return a monotonic status reconciled against the append-only event ledger."""
    event_types = list(
        session.scalars(
            select(ReportStatusEvent.event_type).where(
                ReportStatusEvent.client_report_id == report.id
            )
        )
    )
    if not event_types:
        raise ApiError(INTERNAL_ERROR, "The report event state is inconsistent.", 500)

    ledger_status = (
        ReportStatus.COPIED if ReportEventType.COPIED in event_types else ReportStatus.OPENED
    )
    priority = {
        ReportStatus.DRAFT: 0,
        ReportStatus.OPENED: 1,
        ReportStatus.COPIED: 2,
    }
    effective_status = max(
        (report.status, ledger_status),
        key=priority.__getitem__,
    )
    report.status = effective_status
    return effective_status.value


def _event_read(
    session: Session,
    report: ClientReport,
    event: ReportStatusEvent,
    *,
    replayed: bool,
) -> ReportEventRead:
    current_status = _event_status(session, report)
    return ReportEventRead(
        report_id=report.id,
        event_id=event.id,
        event_type=event.event_type,
        status=cast(Literal["OPENED", "COPIED"], current_status),
        recorded_at=event.created_at,
        replayed=replayed,
    )


@router.post(
    "/reports/{report_id}/events",
    response_model=ReportEventRead,
)
def record_report_event(
    report_id: uuid.UUID,
    payload: ReportEventCreate,
    response: Response,
    session: Annotated[Session, Depends(get_session)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ReportEventRead:
    """Append OPENED/COPIED local-action telemetry atomically; never claim delivery."""
    key = idempotency_key.strip() if isinstance(idempotency_key, str) else ""
    if not key or len(key) > _MAX_IDEMPOTENCY_KEY_LENGTH:
        raise ApiError(
            REPORT_EVENT_INVALID,
            "A non-empty Idempotency-Key of at most 256 characters is required.",
            422,
        )
    try:
        event_type = ReportEventType(payload.event_type)
    except ValueError as exc:
        raise ApiError(
            REPORT_EVENT_INVALID,
            "event_type must be OPENED or COPIED.",
            422,
        ) from exc

    fingerprint = hashlib.sha256(f"saqr-report-event-v1:{event_type.value}".encode()).hexdigest()

    with session.begin():
        report = session.scalar(
            select(ClientReport).where(ClientReport.id == report_id).with_for_update()
        )
        if report is None:
            raise ApiError(RESOURCE_NOT_FOUND, "The requested report was not found.", 404)
        batch = session.get(Batch, report.batch_id)
        if batch is None:
            raise ApiError(RESOURCE_NOT_FOUND, "The requested report was not found.", 404)

        record = session.scalar(
            select(IdempotencyRecord)
            .where(
                IdempotencyRecord.client_id == batch.client_id,
                IdempotencyRecord.operation == _REPORT_EVENT_OPERATION,
                IdempotencyRecord.scope_resource_id == report.id,
                IdempotencyRecord.key == key,
            )
            .with_for_update()
        )

        if record is not None:
            if record.request_fingerprint != fingerprint:
                raise ApiError(
                    IDEMPOTENCY_KEY_REUSED,
                    "This Idempotency-Key was already used with a different report event.",
                    409,
                )
            if record.status is not IdempotencyStatus.COMPLETED or record.resource_id is None:
                raise ApiError(INTERNAL_ERROR, "The report event record is incomplete.", 500)
            original_event = session.get(ReportStatusEvent, record.resource_id)
            if original_event is None:
                raise ApiError(INTERNAL_ERROR, "The original report event was not found.", 500)
            response.status_code = status.HTTP_200_OK
            return _event_read(session, report, original_event, replayed=True)

        record = IdempotencyRecord(
            client_id=batch.client_id,
            operation=_REPORT_EVENT_OPERATION,
            scope_resource_id=report.id,
            key=key,
            request_fingerprint=fingerprint,
            status=IdempotencyStatus.IN_PROGRESS,
        )
        session.add(record)
        session.flush()

        event = ReportStatusEvent(
            client_report_id=report.id,
            event_type=event_type,
            idempotency_key=key,
        )
        session.add(event)
        session.flush()

        if event_type is ReportEventType.COPIED:
            report.status = ReportStatus.COPIED
        elif report.status is ReportStatus.DRAFT:
            report.status = ReportStatus.OPENED

        record.resource_id = event.id
        record.status = IdempotencyStatus.COMPLETED
        session.flush()
        response.status_code = status.HTTP_201_CREATED
        return _event_read(session, report, event, replayed=False)
