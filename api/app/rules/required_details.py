"""R1_REQUIRED_DETAILS — configured required fields present (pure)."""

from __future__ import annotations

from app.rules.ruleset import Ruleset
from app.rules.types import R1, FindingCandidate, InvoiceFacts, Outcome, RuleResult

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


def _is_missing(value: object) -> bool:
    if value is None:
        return True
    return isinstance(value, str) and not value.strip()  # 0 fils is present, not missing


def _severity(field_key: str, ruleset: Ruleset) -> tuple[str, str, str]:
    """Return (severity, message_template_id, severity_key) for a missing field."""
    if field_key in _TAX_IDENTIFIER_FIELDS:
        key, template = "missing_required_tax_identifier", "r1.missing_required_tax_identifier"
    else:
        key, template = "missing_required_detail", "r1.missing_required_detail"
    # An explicit per-rule severity entry overrides the R1 default (contract 26, section 7).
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
        if not _is_missing(getter(facts)):
            continue
        severity, template, key = _severity(field_key, ruleset)
        findings.append(
            FindingCandidate(
                rule_id=R1,
                severity=severity,  # type: ignore[arg-type]
                field_key=field_key,
                message=f"Required detail '{field_key}' is missing and requires review.",
                message_template_id=template,
                evidence={"missing_field": field_key, "severity_key": key},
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
            "missing_fields": [f.field_key for f in findings],
        },
    )
