"""Shared rule I/O types. Rules are pure: facts + ruleset in, results out."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from app.services.arithmetic import LineItem

R1 = "R1_REQUIRED_DETAILS"
R2 = "R2_VAT_ARITHMETIC"
R3 = "R3_CHECK_RECORD"
R4 = "R4_POSSIBLE_DUPLICATE"

Outcome = Literal["PASS", "FINDING", "NOT_EVALUABLE", "DISABLED"]


@dataclass(frozen=True)
class InvoiceFacts:
    """Validated extraction facts for one invoice. None means unknown/unreadable."""

    invoice_number: str | None = None
    invoice_date: date | None = None
    supplier_name: str | None = None
    supplier_trn: str | None = None
    buyer_name: str | None = None
    buyer_trn: str | None = None
    line_items: tuple[LineItem, ...] = ()
    subtotal_fils: int | None = None
    total_vat_fils: int | None = None
    grand_total_fils: int | None = None
    # Derived by the service from persisted CheckRecords before R3 (contract 26, D3).
    check_record_attached: bool = False


@dataclass(frozen=True)
class FindingCandidate:
    """A rule finding ready to be persisted (always OPEN when created)."""

    rule_id: str
    severity: Literal["HIGH", "MEDIUM"]
    field_key: str
    message: str
    message_template_id: str
    evidence: dict[str, Any]
    source_ref: str
    ruleset_version: str
    status: Literal["OPEN"] = "OPEN"


@dataclass(frozen=True)
class RuleResult:
    rule_id: str
    outcome: Outcome
    findings: tuple[FindingCandidate, ...] = ()
    facts: dict[str, Any] = field(default_factory=dict)
    reason: str | None = None  # why NOT_EVALUABLE / DISABLED
