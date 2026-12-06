"""R1_REQUIRED_DETAILS — configured required fields present (pure)."""

from __future__ import annotations

from app.rules.ruleset import Ruleset
from app.rules.types import R1, FindingCandidate, InvoiceFacts, Outcome, RuleResult, Severity

_TAX_IDENTIFIER_FIELDS = frozenset({"supplier.trn", "buyer.trn"})

_FIELD_GETTERS = {
    "invoice_number": lambda f: f.invoice_number,
    "invoice_date": lambda f: f.invoice_date,
    "supplier.name": lambda f: f.supplier_name,
    "supplier.trn": lambda f: f.supplier_trn,
    "buyer.name": lambda f: f.buyer_name,
    "buyer.trn": lambda f: f.buyer_trn,
    "totals.subtotal_fils": lambda f: f.subtotal_fils,
    "totals.total_vat_fils": lambda f: f.total_vat_fils,
    "totals.grand_total_fils": lambda f: f.grand_total_fils,
}


def _is_unavailable_in_extraction(value: object) -> bool:
    """None/blank means the extraction has no usable value, not source absence."""
    if value is None:
        return True
    return isinstance(value, str) and not value.strip()


def _severity(field_key: str, ruleset: Ruleset) -> tuple[Severity, str, str]:
    """Return provisional severity, extraction-gap template, and config key."""
    if field_key in _TAX_IDENTIFIER_FIELDS:
        key, template = "missing_required_tax_identifier", "r1.tax_identifier_extraction_gap"
    else:
        key, template = "missing_required_detail", "r1.required_detail_extraction_gap"
    # These fixture severities are provisional and do not establish legal absence.
    return ruleset.severity_map.get(R1, ruleset.severity_map[key]), template, key


def evaluate_required_details(facts: InvoiceFacts, ruleset: Ruleset) -> RuleResult:
    cfg = ruleset.required_details
    if not cfg.enabled:
        return RuleResult(R1, "DISABLED", reason="rule_disabled")

    findings: list[FindingCandidate] = []
    for field_key in cfg.required_fields:
        getter = _FIELD_GETTERS.get(field_key)
        if getter is None:
            raise ValueError(f"Unknown required field in ruleset: {field_key}")
        if not _is_unavailable_in_extraction(getter(facts)):
            continue
        severity, template, key = _severity(field_key, ruleset)
        findings.append(
            FindingCandidate(
                rule_id=R1,
                severity=severity,
                field_key=field_key,
                message=(
                    f"Required detail '{field_key}' is not available in extracted data; "
                    "verify the source document."
                ),
                message_template_id=template,
                evidence={
                    "field_key": field_key,
                    "field_state": "extraction_gap",
                    "source_document_absence_confirmed": False,
                    "severity_policy_key": key,
                    "severity_policy_status": ruleset.status,
                },
                source_ref=cfg.source_ref,
                ruleset_version=ruleset.version,
            )
        )
    outcome: Outcome = "FINDING" if findings else "PASS"
    return RuleResult(
        R1,
        outcome,
        tuple(findings),
        {
            "checked_fields": list(cfg.required_fields),
            "extraction_gap_fields": [f.field_key for f in findings],
        },
    )
