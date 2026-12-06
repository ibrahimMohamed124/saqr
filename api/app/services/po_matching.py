"""Deterministic invoice-to-purchase-order matching (pure; no I/O, no LLM).

STATUS: library only. The repository defines no purchase-order record source (no model,
ingestion API or approved policy), so this module is intentionally NOT wired into the worker.
Callers must pass real PO records; nothing here fabricates a PO or treats missing data as a
match. All money is integer fils; quantities are Decimal.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum


class MatchStatus(StrEnum):
    EXACT = "EXACT"
    PARTIAL = "PARTIAL"
    MISMATCH = "MISMATCH"
    MISSING_PO = "MISSING_PO"
    AMBIGUOUS = "AMBIGUOUS"
    MANUAL_REVIEW = "MANUAL_REVIEW"


@dataclass(frozen=True)
class PoLine:
    sku: str
    quantity: Decimal
    unit_price_fils: int


@dataclass(frozen=True)
class PurchaseOrder:
    po_id: str
    po_number: str
    supplier_key: str | None
    currency: str
    lines: tuple[PoLine, ...]
    total_fils: int


@dataclass(frozen=True)
class InvoiceLine:
    sku: str | None
    quantity: Decimal | None
    unit_price_fils: int | None


@dataclass(frozen=True)
class InvoiceForMatch:
    po_number: str | None
    supplier_key: str | None
    currency: str | None
    lines: tuple[InvoiceLine, ...]
    total_fils: int | None


@dataclass(frozen=True)
class MatchPolicy:
    """Explicit, configurable tolerances. Boundaries are inclusive."""

    total_tolerance_fils: int = 0
    unit_price_tolerance_fils: int = 0
    quantity_tolerance: Decimal = Decimal(0)

    def __post_init__(self) -> None:
        if (
            self.total_tolerance_fils < 0
            or self.unit_price_tolerance_fils < 0
            or self.quantity_tolerance < 0
        ):
            raise ValueError("Tolerances must be non-negative")


@dataclass(frozen=True)
class MatchResult:
    status: MatchStatus
    po_id: str | None
    reasons: tuple[str, ...]
    supporting_po_ids: tuple[str, ...] = field(default=())


def match_invoice_to_po(
    invoice: InvoiceForMatch,
    candidates: tuple[PurchaseOrder, ...],
    policy: MatchPolicy = MatchPolicy(),  # noqa: B008 - frozen, immutable default
) -> MatchResult:
    if invoice.po_number is None or not invoice.po_number.strip():
        return MatchResult(MatchStatus.MANUAL_REVIEW, None, ("invoice_po_number_unavailable",))
    wanted = invoice.po_number.strip().casefold()
    pool = tuple(po for po in candidates if po.po_number.strip().casefold() == wanted)
    if not pool:
        return MatchResult(MatchStatus.MISSING_PO, None, ("no_po_record_for_number",))
    if len(pool) > 1:
        return MatchResult(
            MatchStatus.AMBIGUOUS,
            None,
            ("multiple_po_records_for_number",),
            tuple(po.po_id for po in pool),
        )
    po = pool[0]
    hard: list[str] = []
    soft: list[str] = []

    if invoice.supplier_key is None or po.supplier_key is None:
        return MatchResult(
            MatchStatus.MANUAL_REVIEW, po.po_id, ("supplier_identity_unavailable",), (po.po_id,)
        )
    if invoice.supplier_key != po.supplier_key:
        hard.append("supplier_mismatch")
    if invoice.currency is None:
        return MatchResult(
            MatchStatus.MANUAL_REVIEW, po.po_id, ("invoice_currency_unavailable",), (po.po_id,)
        )
    if invoice.currency != po.currency:
        hard.append("currency_mismatch")

    by_sku = {line.sku: line for line in po.lines}
    for index, line in enumerate(invoice.lines):
        if line.sku is None or line.quantity is None or line.unit_price_fils is None:
            soft.append(f"line_{index}_incomplete")
            continue
        po_line = by_sku.get(line.sku)
        if po_line is None:
            hard.append(f"line_{index}_not_on_po")
            continue
        if abs(line.quantity - po_line.quantity) > policy.quantity_tolerance:
            hard.append(f"line_{index}_quantity_mismatch")
        if abs(line.unit_price_fils - po_line.unit_price_fils) > policy.unit_price_tolerance_fils:
            hard.append(f"line_{index}_price_mismatch")

    if invoice.total_fils is None:
        soft.append("invoice_total_unavailable")
    elif abs(invoice.total_fils - po.total_fils) > policy.total_tolerance_fils:
        hard.append("total_mismatch")

    support = (po.po_id,)
    if hard:
        return MatchResult(MatchStatus.MISMATCH, po.po_id, tuple(hard + soft), support)
    if soft:
        return MatchResult(MatchStatus.PARTIAL, po.po_id, tuple(soft), support)
    return MatchResult(MatchStatus.EXACT, po.po_id, ("all_supported_fields_match",), support)
