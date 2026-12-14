"""Public, redacted independent OCR and extraction reliability evidence."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.finding import InvoiceBoxRead


class ReceiptTotalsRead(BaseModel):
    """Independent reading of a printed receipt summary; not an R2 result."""

    model_config = ConfigDict(extra="forbid", strict=True)
    subtotal_fils: int = Field(ge=0)
    vat_fils: int = Field(ge=0)
    total_fils: int = Field(ge=0)
    rate_bps: int = Field(ge=0, le=10000)
    sum_matches: bool

    @classmethod
    def compare(cls, subtotal: int, vat: int, total: int, rate_bps: int) -> ReceiptTotalsRead:
        return cls(
            subtotal_fils=subtotal,
            vat_fils=vat,
            total_fils=total,
            rate_bps=rate_bps,
            sum_matches=subtotal + vat == total,
        )


SourceFieldKey = Literal[
    "invoice_number",
    "invoice_date",
    "supplier.name",
    "buyer.name",
    "supplier.address",
    "buyer.address",
    "supplier.trn",
    "buyer.trn",
    "subtotal_fils",
    "total_vat_fils",
    "grand_total_fils",
]
SourceFieldStatus = Literal[
    "corroborated",
    "missing",
    "not_observed",
    "conflict",
    "ambiguous",
    "low_confidence",
]
SourceTableStatus = Literal["corroborated", "unsupported", "conflict", "low_confidence"]
SourceRetryOutcome = Literal[
    "not_needed_or_unsupported", "budget_exhausted", "completed", "failed",
]
OCRErrorRead = Literal["OCR_UNAVAILABLE", "OCR_TIMEOUT", "OCR_INVALID_OUTPUT"]


class SourceFieldEvidenceRead(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    field_key: SourceFieldKey
    status: SourceFieldStatus
    confidence_pct: float | None = Field(default=None, ge=0, le=100)
    explicit_aed: bool
    box: InvoiceBoxRead | None = None

    @model_validator(mode="after")
    def validate_source_box(self) -> SourceFieldEvidenceRead:
        if self.status == "corroborated":
            if self.box is None or self.confidence_pct is None:
                raise ValueError("Corroborated fields require source confidence and geometry")
            if self.box.field_key != self.field_key:
                raise ValueError("Source box does not match its field")
            if self.box.confidence is None or abs(
                self.box.confidence * 100 - self.confidence_pct
            ) > 0.01:
                raise ValueError("Source confidence does not match box confidence")
        elif self.box is not None:
            raise ValueError("Uncorroborated fields cannot publish a source box")
        if self.explicit_aed and self.field_key not in {
            "subtotal_fils", "total_vat_fils", "grand_total_fils",
        }:
            raise ValueError("Explicit AED evidence only applies to money fields")
        return self


class SourceEvidencePassRead(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    policy_version: Literal["r2-source-gate-v1"]
    r2_ready: bool
    fields: list[SourceFieldEvidenceRead] = Field(max_length=20)
    table_status: SourceTableStatus

    @model_validator(mode="after")
    def validate_field_uniqueness(self) -> SourceEvidencePassRead:
        keys = [item.field_key for item in self.fields]
        if len(keys) != len(set(keys)):
            raise ValueError("Source evidence contains duplicate fields")
        return self


class SourceEvidenceRead(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    policy_version: Literal["r2-source-gate-v1"]
    first_pass: SourceEvidencePassRead
    final_pass: SourceEvidencePassRead
    ocr_error: OCRErrorRead | None = None
    admitted_model_calls: int = Field(ge=1, le=2)
    retry_outcome: SourceRetryOutcome

    @model_validator(mode="after")
    def validate_policy_versions(self) -> SourceEvidenceRead:
        if (
            self.first_pass.policy_version != self.policy_version
            or self.final_pass.policy_version != self.policy_version
        ):
            raise ValueError("Source evidence policy versions must agree")
        return self
