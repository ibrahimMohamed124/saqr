"""Public request/response contracts for bilingual client reports."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import ReportEventType, ReportStatus
from app.schemas.supplier_note import SupplierNoteRead


class ReportLocale(StrEnum):
    EN = "en"
    AR = "ar"


class ReportGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: ReportLocale


class ReportEventCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Kept as a string so the route can return the stable REPORT_EVENT_INVALID code.
    event_type: str = Field(min_length=1, max_length=16)


class ClientReportRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    batch_id: uuid.UUID
    client_id: uuid.UUID
    is_demo: bool
    language: ReportLocale
    version: int = Field(ge=1)
    source_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    is_current: Literal[True]
    body: str = Field(min_length=1, max_length=12000)
    status: ReportStatus
    supplier_notes: list[SupplierNoteRead]


class ReportEventRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    report_id: uuid.UUID
    event_id: uuid.UUID
    event_type: ReportEventType
    status: Literal["OPENED", "COPIED"]
    recorded_at: datetime
    replayed: bool
