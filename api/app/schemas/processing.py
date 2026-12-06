"""Narrow responses for I.05 processing lifecycle mutations."""

from uuid import UUID

from pydantic import BaseModel

from app.models.enums import InvoiceStatus
from app.schemas.uploads import UploadedInvoice


class InvoiceRetryReceipt(BaseModel):
    id: UUID
    status: InvoiceStatus
    attempt_id: UUID
    attempt_number: int


class DemoBatchReceipt(BaseModel):
    batch_id: UUID
    seed_version: str
    replayed: bool
    accepted: int
    invoices: list[UploadedInvoice]
