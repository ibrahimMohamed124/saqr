from decimal import Decimal as D

import pytest

from app.services.po_matching import (
    InvoiceForMatch,
    InvoiceLine,
    MatchPolicy,
    MatchResult,
    MatchStatus,
    PoLine,
    PurchaseOrder,
    match_invoice_to_po,
)

DEFAULT_POLICY = MatchPolicy()
PO = PurchaseOrder("po-1", "PO-100", "trn:100000000000003", "AED",
                   (PoLine("A", D(10), 500),), 5000)


def inv(**kw: object) -> InvoiceForMatch:
    base = dict(po_number="po-100", supplier_key="trn:100000000000003", currency="AED",
                lines=(InvoiceLine("A", D(10), 500),), total_fils=5000)
    base.update(kw)
    return InvoiceForMatch(**base)  # type: ignore[arg-type]


def status(
    invoice: InvoiceForMatch,
    pos: tuple[PurchaseOrder, ...] = (PO,),
    policy: MatchPolicy = DEFAULT_POLICY,
) -> MatchResult:
    return match_invoice_to_po(invoice, pos, policy)


def test_exact() -> None:
    r = status(inv())
    assert r.status is MatchStatus.EXACT and r.supporting_po_ids == ("po-1",)


def test_missing_po_is_not_a_match() -> None:
    assert status(inv(), pos=()).status is MatchStatus.MISSING_PO


def test_invoice_without_po_number_goes_to_manual_review() -> None:
    assert status(inv(po_number=None)).status is MatchStatus.MANUAL_REVIEW


def test_ambiguous_duplicate_po_numbers() -> None:
    other = PurchaseOrder("po-2", "PO-100", PO.supplier_key, "AED", PO.lines, 5000)
    r = status(inv(), pos=(PO, other))
    assert r.status is MatchStatus.AMBIGUOUS and r.po_id is None


@pytest.mark.parametrize(("kw", "reason"), [
    ({"supplier_key": "trn:999999999999999"}, "supplier_mismatch"),
    ({"currency": "USD"}, "currency_mismatch"),
    ({"lines": (InvoiceLine("A", D(11), 500),), "total_fils": 5000}, "line_0_quantity_mismatch"),
    ({"lines": (InvoiceLine("A", D(10), 501),)}, "line_0_price_mismatch"),
    ({"total_fils": 5001}, "total_mismatch"),
    ({"lines": (InvoiceLine("Z", D(10), 500),)}, "line_0_not_on_po"),
])
def test_mismatches(kw: dict[str, object], reason: str) -> None:
    r = status(inv(**kw))
    assert r.status is MatchStatus.MISMATCH and reason in r.reasons


def test_partial_when_data_missing_but_nothing_contradicts() -> None:
    r = status(inv(total_fils=None))
    assert r.status is MatchStatus.PARTIAL


def test_unknown_supplier_identity_never_matches() -> None:
    assert status(inv(supplier_key=None)).status is MatchStatus.MANUAL_REVIEW


def test_tolerance_boundaries_are_inclusive() -> None:
    policy = MatchPolicy(total_tolerance_fils=5, unit_price_tolerance_fils=2,
                         quantity_tolerance=D("0.5"))
    ok = inv(total_fils=5005, lines=(InvoiceLine("A", D("10.5"), 502),))
    assert status(ok, policy=policy).status is MatchStatus.EXACT
    over = inv(total_fils=5006)
    assert status(over, policy=policy).status is MatchStatus.MISMATCH


def test_negative_tolerance_rejected() -> None:
    with pytest.raises(ValueError):
        MatchPolicy(total_tolerance_fils=-1)
