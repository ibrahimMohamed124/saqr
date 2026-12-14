"""Public invoice-detail DTOs for the review and canonical-page viewer."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.models.enums import InvoiceStatus
from app.schemas.finding import FindingRead
from app.schemas.investigation import InvestigationRead
from app.schemas.source_evidence import ReceiptTotalsRead, SourceEvidenceRead

PageMime = Literal["image/png", "image/jpeg", "image/webp"]
SaqrMood = Literal["calm", "thinking", "suspicious", "alarmed"]


class InvoicePageRead(BaseModel):
    page_index: int = Field(ge=0)
    width_px: int = Field(gt=0)
    height_px: int = Field(gt=0)
    mime_type: PageMime


class SaqrRead(BaseModel):
    mood: SaqrMood
    line: str = Field(min_length=1, max_length=500)
    line_verified: Literal[True] = True
    finding_id: uuid.UUID


class InvoiceDetailRead(BaseModel):
    id: uuid.UUID
    batch_id: uuid.UUID
    invoice_number: str | None
    pages: list[InvoicePageRead]
    status: InvoiceStatus
    receipt_totals: ReceiptTotalsRead | None = None
    extraction: dict[str, Any] | None
    findings: list[FindingRead]
    investigations: list[InvestigationRead] = Field(default_factory=list)
    source_evidence: SourceEvidenceRead | None = None
    saqr: SaqrRead | None
