"""Public DTOs for client-forwarded supplier notes."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SupplierFollowUpRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    supplier_name: str = Field(min_length=1, max_length=300)
    invoice_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)
    severity: Literal["HIGH", "MEDIUM"]
    issues: list[str] = Field(min_length=1, max_length=30)


class SupplierNoteRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    supplier_key: str = Field(min_length=1, max_length=512)
    finding_ids: list[uuid.UUID]
    body: str = Field(min_length=1, max_length=4000)
    # None is omitted from the wire response. A note without a fully verified follow_up
    # is intentionally rejected by the frontend's report projection (fail closed).
    follow_up: SupplierFollowUpRead | None = None
