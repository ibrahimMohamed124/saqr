"""Integer-fils arithmetic (contract 26, sections 5-6). No floats touch money."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal


def round_half_up(value: Decimal) -> int:
    """Round a Decimal to an integer using ROUND_HALF_UP (away from zero on .5)."""
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class LineItem:
    """Extracted line facts. vat_rate is a PERCENTAGE (5 means 5%). None = unknown."""

    quantity: Decimal | None = None
    unit_price_fils: int | None = None
    taxable_amount_fils: int | None = None
    vat_rate: Decimal | None = None
    vat_amount_fils: int | None = None


@dataclass(frozen=True)
class LineRecomputation:
    index: int
    taxable_fils: int | None
    vat_fils: int | None
    taxable_source: str  # "quantity_x_unit_price" | "extracted_taxable" | "unavailable"


@dataclass(frozen=True)
class InvoiceRecomputation:
    lines: tuple[LineRecomputation, ...]
    complete: bool  # every line produced taxable and VAT
    subtotal_fils: int | None  # None unless complete
    vat_total_fils: int | None  # None unless complete


def recompute_line(index: int, line: LineItem) -> LineRecomputation:
    """Recompute taxable amount (qty x unit price) and per-line VAT; never mutate inputs."""
    if line.quantity is not None and line.unit_price_fils is not None:
        taxable: int | None = round_half_up(line.quantity * line.unit_price_fils)
        source = "quantity_x_unit_price"
    elif line.taxable_amount_fils is not None:
        taxable = line.taxable_amount_fils
        source = "extracted_taxable"
    else:
        taxable, source = None, "unavailable"

    vat: int | None = None
    if taxable is not None and line.vat_rate is not None:
        vat = round_half_up(Decimal(taxable) * line.vat_rate / Decimal(100))
    return LineRecomputation(index, taxable, vat, source)


def recompute_invoice(lines: tuple[LineItem, ...]) -> InvoiceRecomputation:
    """Round each line's VAT first, then sum the rounded lines."""
    recomputed = tuple(recompute_line(i, line) for i, line in enumerate(lines))
    complete = bool(recomputed) and all(
        r.taxable_fils is not None and r.vat_fils is not None for r in recomputed
    )
    if not complete:
        return InvoiceRecomputation(recomputed, False, None, None)
    return InvoiceRecomputation(
        recomputed,
        True,
        sum(r.taxable_fils for r in recomputed if r.taxable_fils is not None),
        sum(r.vat_fils for r in recomputed if r.vat_fils is not None),
    )


def within_tolerance(extracted_fils: int, recomputed_fils: int, tolerance_fils: int) -> bool:
    return abs(extracted_fils - recomputed_fils) <= tolerance_fils
