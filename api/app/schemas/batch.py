"""Client batch creation and progress response DTOs."""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field

from app.models.enums import BatchStatus, InvoiceStatus, Severity


class BatchCreate(BaseModel):
    client_id: uuid.UUID


class BatchCreateReceipt(BaseModel):
    id: uuid.UUID


class BatchProgress(BaseModel):
    total: int = Field(ge=0)
    ready: int = Field(ge=0)
    manual_review: int = Field(ge=0)
    failed: int = Field(ge=0)


class InvoiceSummary(BaseModel):
    id: uuid.UUID
    invoice_number: str | None
    status: InvoiceStatus
    risk_level: Severity | None
    input_vat_fils: int | None = Field(ge=0)
    retryable: bool = False


class BatchRead(BaseModel):
    id: uuid.UUID
    client_id: uuid.UUID
    status: BatchStatus
    currency: str
    progress: BatchProgress
    vat_at_risk_fils: int = Field(ge=0)
    vat_at_risk_unquantified_invoice_count: int = Field(ge=0)
    invoices: list[InvoiceSummary]
