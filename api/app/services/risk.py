"""Risk derivation and VAT-at-risk aggregation (contract 26, sections 6-7)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

Severity = Literal["HIGH", "MEDIUM"]
QUALIFYING_SEVERITIES = frozenset({"HIGH", "MEDIUM"})


@dataclass(frozen=True)
class FindingState:
    severity: str
    status: str  # OPEN | ACCEPTED


@dataclass(frozen=True)
class RiskInvoice:
    """One invoice's risk inputs; findings for that invoice are grouped in one tuple."""

    status: str  # invoice lifecycle status; only READY invoices count
    input_vat_fils: int | None  # extracted VAT; None = unknown
    findings: tuple[FindingState, ...] = ()


@dataclass(frozen=True)
class VatAtRisk:
    vat_at_risk_fils: int
    unquantified_invoice_count: int


def derive_risk_level(findings: Iterable[FindingState]) -> Severity | None:
    """HIGH if any OPEN HIGH; else MEDIUM if any OPEN MEDIUM; else None (never LOW/CLEAR)."""
    open_severities = {f.severity for f in findings if f.status == "OPEN"}
    if "HIGH" in open_severities:
        return "HIGH"
    if "MEDIUM" in open_severities:
        return "MEDIUM"
    return None


def _validate_money(value: int | None) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"Invalid money amount (expected non-negative integer fils): {value!r}")


def compute_vat_at_risk(invoices: Iterable[RiskInvoice]) -> VatAtRisk:
    """Each qualifying READY invoice counts once, however many findings it has.

    The input iterable must contain one RiskInvoice per invoice identity, with that
    invoice's findings grouped in its `findings` tuple. The future I.06 caller must group
    rows by invoice before constructing these values. This function does not deduplicate
    identities or query persistence.

    Null input VAT is never zero or recomputed: it is omitted from the sum and counted.
    """
    total = 0
    unquantified = 0
    for invoice in invoices:
        _validate_money(invoice.input_vat_fils)
        if invoice.status != "READY":
            continue
        if not any(
            f.status == "OPEN" and f.severity in QUALIFYING_SEVERITIES for f in invoice.findings
        ):
            continue
        if invoice.input_vat_fils is None:
            unquantified += 1
        else:
            total += invoice.input_vat_fils
    return VatAtRisk(total, unquantified)
