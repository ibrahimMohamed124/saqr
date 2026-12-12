"""Public, redacted Investigator audit-trail DTOs."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

ToolNameRead = Literal[
    "supplier_lookup",
    "similar_invoices",
    "rule_source_lookup",
    "vat_calculator",
    "unknown",
]
ToolOutcomeRead = Literal[
    "found",
    "not_found",
    "unavailable",
    "rejected",
    "timeout",
    "failed",
    "interrupted",
]
InvestigationStatusRead = Literal["VERIFIED", "MANUAL_REVIEW", "FAILED"]
InvestigationActionRead = Literal[
    "REQUEST_CORRECTED_INVOICE",
    "REQUEST_MISSING_RECORD",
    "REVIEW_POSSIBLE_DUPLICATE",
    "VERIFY_SUPPLIER_DETAILS",
    "MANUAL_REVIEW",
    "NO_ACTION",
]


class InvestigationToolCallRead(BaseModel):
    """Only bounded tool metadata is public; arguments, results and fact IDs stay private."""

    tool: ToolNameRead
    outcome: ToolOutcomeRead
    duration_ms: int | None = Field(default=None, ge=0)


class InvestigationRead(BaseModel):
    """One current-attempt Investigator result for a single deterministic finding."""

    finding_id: UUID
    status: InvestigationStatusRead
    recommendation_verified: bool
    action: InvestigationActionRead | None = None
    recommendation_en: str | None = Field(default=None, min_length=1, max_length=500)
    recommendation_ar: str | None = Field(default=None, min_length=1, max_length=500)
    guard_version: str | None = Field(default=None, min_length=1, max_length=80)
    tool_calls: list[InvestigationToolCallRead] = Field(default_factory=list, max_length=5)
