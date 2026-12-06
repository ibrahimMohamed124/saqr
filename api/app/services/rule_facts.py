"""Project untrusted extraction DTO values into the deterministic rule input shape."""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal, InvalidOperation

from app.rules.check_record import derive_check_record_attached
from app.rules.ruleset import Ruleset
from app.rules.types import InvoiceFacts
from app.schemas.extraction import InvoiceExtraction
from app.services.arithmetic import LineItem, validate_money_fils


def _decimal(value: int | float | Decimal | None, field_name: str) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"{field_name} must be a finite numeric value")
    try:
        converted = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{field_name} must be a finite numeric value") from None
    if not converted.is_finite():
        raise ValueError(f"{field_name} must be a finite numeric value")
    return converted


def _money(value: int | None, field_name: str) -> int | None:
    if value is not None:
        validate_money_fils(value, field_name)
    return value


def project_rule_facts(
    extraction: InvoiceExtraction,
    ruleset: Ruleset,
    *,
    check_record_document_kinds: Iterable[str],
) -> InvoiceFacts:
    """Map extraction fields without guessing; caller supplies persisted CheckRecord kinds.

    The caller must pass the final A.03 reliability assessment separately to
    `evaluate_invoice`; this projection does not imply that R2 is ready or establish
    source evidence for R1/R3/R4. The caller must supply rule-eligible facts for those
    checks and must not treat an unreadable/null field as confirmed absent.
    """
    document_kinds = tuple(check_record_document_kinds)
    if any(not isinstance(kind, str) for kind in document_kinds):
        raise ValueError("CheckRecord document kinds must be strings")

    line_items = tuple(
        LineItem(
            quantity=_decimal(line.quantity, f"line_items[{index}].quantity"),
            unit_price_fils=_money(line.unit_price_fils, f"line_items[{index}].unit_price_fils"),
            taxable_amount_fils=_money(
                line.taxable_amount_fils, f"line_items[{index}].taxable_amount_fils"
            ),
            vat_rate=_decimal(line.vat_rate, f"line_items[{index}].vat_rate"),
            vat_amount_fils=_money(line.vat_amount_fils, f"line_items[{index}].vat_amount_fils"),
        )
        for index, line in enumerate(extraction.line_items)
    )

    return InvoiceFacts(
        invoice_number=extraction.invoice_number,
        invoice_date=extraction.invoice_date,
        supplier_name=extraction.supplier.name,
        supplier_trn=extraction.supplier.trn,
        buyer_name=extraction.buyer.name,
        buyer_trn=extraction.buyer.trn,
        line_items=line_items,
        subtotal_fils=_money(extraction.subtotal_fils, "subtotal_fils"),
        total_vat_fils=_money(extraction.total_vat_fils, "total_vat_fils"),
        grand_total_fils=_money(extraction.grand_total_fils, "grand_total_fils"),
        check_record_attached=derive_check_record_attached(document_kinds, ruleset),
    )
