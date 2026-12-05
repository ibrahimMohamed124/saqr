"""Invoice page retrieval and separate R3 supporting-record uploads."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.errors import (
    INTERNAL_ERROR,
    INVOICE_NOT_RETRYABLE,
    RESOURCE_NOT_FOUND,
    ApiError,
)
from app.db.session import get_session
from app.models.batch import Batch
from app.models.enums import BatchStatus, InvoiceStatus, ProcessingAttemptStatus
from app.models.invoice import CheckRecord, Invoice, InvoicePage, ProcessingAttempt
from app.schemas.processing import InvoiceRetryReceipt
from app.schemas.uploads import CheckRecordReceipt
from app.services.private_storage import PrivateFileStorage
from app.services.processing import (
    is_retryable_error,
    process_invoice_attempt,
    queue_invoice_attempt,
    queue_invoice_reprocessing,
    recover_stale_attempts,
)
from app.services.upload_files import PreparedCheckRecordUpload, prepare_check_record_upload

router = APIRouter(tags=["invoices"])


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
        .where(Invoice.id == invoice_id, InvoicePage.page_index == page_index)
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
    queued_attempt_id: uuid.UUID | None = None
    try:
        prepared_upload = await prepare_check_record_upload(
            file,
            storage,
            max_bytes=settings.max_upload_bytes,
            max_pages=settings.max_upload_pages,
        )
        prepared = prepared_upload

        def persist_check_record() -> CheckRecordReceipt:
            nonlocal promoted, queued_attempt_id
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
                queued_attempt = queue_invoice_reprocessing(session, invoice)
                queued_attempt_id = queued_attempt.id
                session.refresh(record)
                return CheckRecordReceipt.model_validate(record)

        receipt = await run_in_threadpool(persist_check_record)
        if queued_attempt_id is not None:
            background_tasks.add_task(process_invoice_attempt, invoice_id, queued_attempt_id)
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
        if invoice.status is not InvoiceStatus.FAILED or invoice.current_attempt_id is None:
            raise ApiError(
                INVOICE_NOT_RETRYABLE,
                "Only a failed invoice with a retryable processing error can be retried.",
                409,
            )
        previous = session.scalar(
            select(ProcessingAttempt)
            .where(ProcessingAttempt.id == invoice.current_attempt_id)
            .with_for_update()
        )
        if (
            previous is None
            or previous.invoice_id != invoice.id
            or previous.status is not ProcessingAttemptStatus.FAILED
            or not is_retryable_error(previous.error_code)
        ):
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

    background_tasks.add_task(process_invoice_attempt, invoice_id, attempt.id)
    return receipt
