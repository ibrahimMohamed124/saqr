from app.services.risk import FindingState, RiskInvoice, compute_vat_at_risk, derive_risk_level

OPEN_H = FindingState("HIGH", "OPEN")
OPEN_M = FindingState("MEDIUM", "OPEN")
ACCEPTED_H = FindingState("HIGH", "ACCEPTED")


def test_risk_level_derivation() -> None:
    assert derive_risk_level([OPEN_M, OPEN_H]) == "HIGH"
    assert derive_risk_level([OPEN_M]) == "MEDIUM"
    assert derive_risk_level([ACCEPTED_H]) is None
    assert derive_risk_level([]) is None


def test_invoice_counted_once_regardless_of_finding_count() -> None:
    result = compute_vat_at_risk([RiskInvoice("READY", 5000, (OPEN_H, OPEN_M, OPEN_H))])
    assert (result.vat_at_risk_fils, result.unquantified_invoice_count) == (5000, 0)


def test_null_vat_is_unquantified_never_zero() -> None:
    result = compute_vat_at_risk([RiskInvoice("READY", None, (OPEN_H,)), RiskInvoice("READY", 700, (OPEN_M,))])
    assert (result.vat_at_risk_fils, result.unquantified_invoice_count) == (700, 1)


def test_only_ready_invoices_with_open_findings_count() -> None:
    invoices = [
        RiskInvoice("NEEDS_MANUAL_REVIEW", 100, (OPEN_H,)),
        RiskInvoice("FAILED", 100, (OPEN_H,)),
        RiskInvoice("READY", 100, (ACCEPTED_H,)),
        RiskInvoice("READY", 100, ()),
        RiskInvoice("READY", 250, (OPEN_M,)),
    ]
    assert compute_vat_at_risk(invoices).vat_at_risk_fils == 250


def test_invalid_money_is_rejected() -> None:
    for bad in (-1, 1.5, True, "100"):
        try:
            compute_vat_at_risk([RiskInvoice("READY", bad, (OPEN_H,))])  # type: ignore[arg-type]
        except ValueError:
            continue
        raise AssertionError(f"accepted invalid money {bad!r}")
