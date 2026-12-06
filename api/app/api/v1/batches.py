"""Batch-scoped invoice upload endpoints."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, File, Response, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.errors import (
    BATCH_LIMIT_REACHED,
    DEMO_BATCH_NOT_EMPTY,
    INTERNAL_ERROR,
    RESOURCE_NOT_FOUND,
    ApiError,
)
from app.db.session import get_session
from app.models.batch import Batch
from app.models.client import Client
from app.models.enums import BatchStatus, InvoiceStatus, ProcessingAttemptStatus
from app.models.invoice import Invoice, InvoicePage, ProcessingAttempt
from app.schemas.batch import (
    BatchCreate,
    BatchCreateReceipt,
    BatchProgress,
    BatchRead,
    InvoiceSummary,
)
from app.schemas.processing import DemoBatchReceipt
from app.schemas.uploads import InvoiceUploadReceipt, UploadedInvoice
from app.services.batch_capacity import lock_batch_for_invoice_addition
from app.services.demo_fixtures import DEMO_SEED_VERSION, get_demo_fixtures
from app.services.private_storage import PrivateFileStorage
from app.services.processing import (
    is_invoice_retryable,
    process_invoice_attempt,
    queue_invoice_attempt,
)
from app.services.upload_files import PreparedInvoiceUpload, prepare_invoice_upload

# Keep temporary multipart spooling bounded before application-level per-file validation.
# A request may contain several small files, but its aggregate body is capped at one
# configured file limit plus bounded overhead. Larger batches are split across requests.
_UPLOAD_SETTINGS = get_settings()
_MULTIPART_OVERHEAD_PER_PART_BYTES = 64 * 1024
_MAX_INVOICE_UPLOAD_BODY_BYTES = (
    _UPLOAD_SETTINGS.max_upload_bytes
    + (_UPLOAD_SETTINGS.max_batch_invoices + 1) * _MULTIPART_OVERHEAD_PER_PART_BYTES
)

router = APIRouter(tags=["batches"])


@router.post("", response_model=BatchCreateReceipt, status_code=status.HTTP_201_CREATED)
def create_batch(
    payload: BatchCreate,
    session: Annotated[Session, Depends(get_session)],
) -> BatchCreateReceipt:
    """Create an empty batch for an existing client. Use synthetic data until auth exists."""
    with session.begin():
        client = session.get(Client, payload.client_id)
        if client is None:
            raise ApiError(RESOURCE_NOT_FOUND, "The requested client was not found.", 404)
        batch = Batch(client_id=client.id, currency="AED", status=BatchStatus.CREATED)
        session.add(batch)
        session.flush()
        receipt = BatchCreateReceipt(id=batch.id)
    return receipt


@router.get("/{batch_id}", response_model=BatchRead)
def get_batch(
    batch_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
) -> BatchRead:
    """Return persisted totals and progress. Use synthetic data until auth/tenant scope exists."""
    batch = session.get(Batch, batch_id)
    if batch is None:
        raise ApiError(RESOURCE_NOT_FOUND, "The requested batch was not found.", 404)

    invoices = list(
        session.scalars(
            select(Invoice)
            .where(Invoice.batch_id == batch_id, Invoice.deleted_at.is_(None))
            .order_by(Invoice.created_at.asc(), Invoice.id.asc())
        )
    )
    current_attempt_ids = {
        invoice.current_attempt_id
        for invoice in invoices
        if invoice.current_attempt_id is not None
    }
    attempts_by_id = {
        attempt.id: attempt
        for attempt in session.scalars(
            select(ProcessingAttempt).where(ProcessingAttempt.id.in_(current_attempt_ids))
        )
    } if current_attempt_ids else {}
    summaries = [
        InvoiceSummary(
            id=invoice.id,
            invoice_number=invoice.invoice_number,
            status=invoice.status,
            risk_level=(
                invoice.risk_level if invoice.status is InvoiceStatus.READY else None
            ),
            input_vat_fils=invoice.input_vat_fils,
            retryable=is_invoice_retryable(
                invoice,
                attempts_by_id.get(invoice.current_attempt_id)
                if invoice.current_attempt_id is not None
                else None,
            ),
        )
        for invoice in invoices
    ]
    return BatchRead(
        id=batch.id,
        client_id=batch.client_id,
        status=batch.status,
        currency=batch.currency,
        progress=BatchProgress(
            total=len(invoices),
            ready=sum(invoice.status is InvoiceStatus.READY for invoice in invoices),
            manual_review=sum(
                invoice.status is InvoiceStatus.NEEDS_MANUAL_REVIEW for invoice in invoices
            ),
            failed=sum(invoice.status is InvoiceStatus.FAILED for invoice in invoices),
        ),
        # These values are written by the processing pipeline. Never recompute VAT in the DTO.
        vat_at_risk_fils=batch.vat_at_risk_fils,
        vat_at_risk_unquantified_invoice_count=(
            batch.vat_at_risk_unquantified_invoice_count
        ),
        invoices=summaries,
    )


@router.post(
    "/{batch_id}/invoices",
    response_model=InvoiceUploadReceipt,
    status_code=status.HTTP_202_ACCEPTED,
    max_body_size=_MAX_INVOICE_UPLOAD_BODY_BYTES,
    form_limits={
        # Permit one over-cap request through parsing so the handler can return the
        # domain-specific BATCH_LIMIT_REACHED response; larger forms are rejected here.
        "max_files": _UPLOAD_SETTINGS.max_batch_invoices + 1,
        "max_fields": 0,
        "max_part_size": 1024,
    },
)
async def upload_invoices(
    batch_id: uuid.UUID,
    files: Annotated[list[UploadFile], File(description="One invoice per file")],
    session: Annotated[Session, Depends(get_session)],
    background_tasks: BackgroundTasks,
) -> InvoiceUploadReceipt:
    """Validate and privately store invoice pages, enforcing the batch cap atomically."""
    settings = get_settings()
    if not files:
        raise ApiError("REQUEST_VALIDATION_FAILED", "At least one invoice file is required.", 422)
    if len(files) > settings.max_batch_invoices:
        raise ApiError(
            BATCH_LIMIT_REACHED,
            f"A batch cannot contain more than {settings.max_batch_invoices} invoices.",
            409,
        )

    storage = PrivateFileStorage(settings.upload_dir)
    prepared: list[PreparedInvoiceUpload] = []
    promoted_keys: list[str] = []
    try:
        # Read/validate/convert before acquiring the Batch row lock; no file processing is
        # performed while a PostgreSQL transaction is held.
        for upload in files:
            prepared.append(
                await prepare_invoice_upload(
                    upload,
                    storage,
                    max_bytes=settings.max_upload_bytes,
                    max_pages=settings.max_upload_pages,
                )
            )

        response_items: list[UploadedInvoice] = []
        attempts: list[tuple[uuid.UUID, uuid.UUID]] = []

        def persist_uploads() -> None:
            with session.begin():
                batch = lock_batch_for_invoice_addition(session, batch_id, len(prepared))
                if batch.demo_seed_version is not None:
                    raise ApiError(
                        DEMO_BATCH_NOT_EMPTY,
                        "The demo batch is sealed and does not accept additional uploads.",
                        409,
                    )

                for item in prepared:
                    invoice = Invoice(
                        batch_id=batch_id,
                        original_filename=item.filename,
                        mime_type=item.mime_type,
                        size_bytes=item.size_bytes,
                        status=InvoiceStatus.UPLOADED,
                    )
                    session.add(invoice)
                    session.flush()
                    attempt = queue_invoice_attempt(session, invoice)
                    attempts.append((invoice.id, attempt.id))
                    response_items.append(
                        UploadedInvoice(id=invoice.id, status=invoice.status)
                    )

                    for page in item.pages:
                        storage.promote(page.staged_path, page.file_key)
                        promoted_keys.append(page.file_key)
                        session.add(
                            InvoicePage(
                                invoice_id=invoice.id,
                                page_index=page.page_index,
                                width_px=page.width_px,
                                height_px=page.height_px,
                                file_key=page.file_key,
                                mime_type=page.mime_type,
                            )
                        )

                batch.status = BatchStatus.PROCESSING
                batch.completed_at = None
                session.flush()

        # SQLAlchemy's synchronous Session must not block the ASGI event loop.
        await run_in_threadpool(persist_uploads)
        for invoice_id, attempt_id in attempts:
            background_tasks.add_task(process_invoice_attempt, invoice_id, attempt_id)

        return InvoiceUploadReceipt(
            batch_id=batch_id,
            accepted=len(response_items),
            invoices=response_items,
        )
    except ApiError:
        for key in promoted_keys:
            storage.remove_key(key)
        raise
    except Exception as exc:
        for key in promoted_keys:
            storage.remove_key(key)
        raise ApiError(
            INTERNAL_ERROR,
            "The upload could not be stored. Please retry the operation.",
            500,
        ) from exc
    finally:
        for item in prepared:
            for page in item.pages:
                storage.remove_stage(page.staged_path)
        for upload in files:
            await upload.close()


@router.post(
    "/{batch_id}/demo",
    response_model=DemoBatchReceipt,
    status_code=status.HTTP_202_ACCEPTED,
)
async def seed_demo_batch(
    batch_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
    background_tasks: BackgroundTasks,
    response: Response,
) -> DemoBatchReceipt:
    """Seed exactly eight synthetic sources, then process them through the normal pipeline."""
    fixtures = get_demo_fixtures()
    settings = get_settings()
    storage = PrivateFileStorage(settings.upload_dir)
    staged: list[tuple[Path, str, int]] = []
    promoted_keys: list[str] = []
    replayed = False
    response_items: list[UploadedInvoice] = []
    attempts: list[tuple[uuid.UUID, uuid.UUID]] = []

    try:
        for fixture in fixtures:
            stage = storage.new_stage_path(".png")
            stage.write_bytes(fixture.png_bytes)
            staged.append((stage, storage.new_key(".png"), len(fixture.png_bytes)))

        def persist_demo() -> None:
            nonlocal replayed
            with session.begin():
                batch = session.scalar(
                    select(Batch).where(Batch.id == batch_id).with_for_update()
                )
                if batch is None:
                    raise ApiError(RESOURCE_NOT_FOUND, "The requested batch was not found.", 404)

                existing_count = session.scalar(
                    select(func.count(Invoice.id)).where(Invoice.batch_id == batch_id)
                ) or 0
                if batch.demo_seed_version == DEMO_SEED_VERSION:
                    replayed = True
                    existing_rows = list(
                        session.scalars(
                            select(Invoice)
                            .where(Invoice.batch_id == batch_id)
                            .order_by(Invoice.created_at, Invoice.id)
                        )
                    )
                    if (
                        len(existing_rows) != len(fixtures)
                        or {row.fixture_id for row in existing_rows}
                        != {item.fixture_id for item in fixtures}
                    ):
                        raise ApiError(
                            DEMO_BATCH_NOT_EMPTY,
                            "The existing demo batch does not match the current seed manifest.",
                            409,
                        )
                    response_items.extend(
                        UploadedInvoice(id=row.id, status=row.status) for row in existing_rows
                    )
                    for row in existing_rows:
                        if row.current_attempt_id is not None:
                            current_attempt = session.get(ProcessingAttempt, row.current_attempt_id)
                            if (
                                current_attempt is not None
                                and current_attempt.status is ProcessingAttemptStatus.QUEUED
                            ):
                                attempts.append((row.id, current_attempt.id))
                    return

                if batch.demo_seed_version is not None or existing_count > 0:
                    raise ApiError(
                        DEMO_BATCH_NOT_EMPTY,
                        "The demo can only be seeded into an empty batch.",
                        409,
                    )
                if len(fixtures) > settings.max_batch_invoices:
                    raise ApiError(
                        BATCH_LIMIT_REACHED,
                        "The demo manifest exceeds the configured batch invoice limit.",
                        409,
                    )

                for fixture, staged_file in zip(fixtures, staged, strict=True):
                    stage_path, file_key, size_bytes = staged_file
                    invoice = Invoice(
                        batch_id=batch_id,
                        original_filename=fixture.filename,
                        mime_type="image/png",
                        size_bytes=size_bytes,
                        status=InvoiceStatus.UPLOADED,
                        fixture_id=fixture.fixture_id,
                    )
                    session.add(invoice)
                    session.flush()
                    attempt = queue_invoice_attempt(session, invoice)
                    attempts.append((invoice.id, attempt.id))
                    response_items.append(UploadedInvoice(id=invoice.id, status=invoice.status))
                    storage.promote(stage_path, file_key)
                    promoted_keys.append(file_key)
                    session.add(
                        InvoicePage(
                            invoice_id=invoice.id,
                            page_index=0,
                            width_px=fixture.width_px,
                            height_px=fixture.height_px,
                            file_key=file_key,
                            mime_type="image/png",
                        )
                    )

                batch.demo_seed_version = DEMO_SEED_VERSION
                batch.status = BatchStatus.PROCESSING
                batch.completed_at = None
                session.flush()

        await run_in_threadpool(persist_demo)
        if replayed:
            response.status_code = status.HTTP_200_OK
        for invoice_id, attempt_id in attempts:
            background_tasks.add_task(process_invoice_attempt, invoice_id, attempt_id)
        return DemoBatchReceipt(
            batch_id=batch_id,
            seed_version=DEMO_SEED_VERSION,
            replayed=replayed,
            accepted=len(response_items),
            invoices=response_items,
        )
    except ApiError:
        for key in promoted_keys:
            storage.remove_key(key)
        raise
    except Exception as exc:
        for key in promoted_keys:
            storage.remove_key(key)
        raise ApiError(
            INTERNAL_ERROR,
            "The demo batch could not be seeded.",
            500,
        ) from exc
    finally:
        for stage, _key, _size in staged:
            storage.remove_stage(stage)
