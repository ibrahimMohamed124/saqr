"""Public invoice finding DTOs; exclude internal rule and provider payloads."""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator

from app.models.enums import FindingStatus, Severity


class FindingEvidenceRead(BaseModel):
    label: str
    value: str


class InvoiceBoxRead(BaseModel):
    """A normalized box relative to the exact canonical page shown in the viewer."""

    field_key: str
    page: int = Field(ge=0)
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    width: float = Field(gt=0, le=1)
    height: float = Field(gt=0, le=1)
    confidence: float | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def validate_bounds(self) -> InvoiceBoxRead:
        if self.x + self.width > 1 or self.y + self.height > 1:
            raise ValueError("Bounding box must remain inside its canonical page")
        return self


class FindingRead(BaseModel):
    id: str
    rule_id: str
    severity: Severity
    status: FindingStatus
    field_key: str | None
    message: str
    boxes: list[InvoiceBoxRead]
    evidence: list[FindingEvidenceRead]
    source_ref: str | None = None
    ruleset_version: str | None = None
