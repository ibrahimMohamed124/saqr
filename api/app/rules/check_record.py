"""R3_CHECK_RECORD — large purchase needs an attached supporting record (pure).

The service derives `check_record_attached` from persisted CheckRecords and the ruleset's
accepted document kinds BEFORE calling this rule; the rule never queries the database.
Provisional basis: grand total >= threshold (inclusive). Legal basis pending confirmation.
"""

from __future__ import annotations

from collections.abc import Iterable

from app.rules.ruleset import Ruleset
from app.rules.types import R3, FindingCandidate, InvoiceFacts, RuleResult
from app.services.arithmetic import validate_money_fils


def derive_check_record_attached(document_kinds: Iterable[str], ruleset: Ruleset) -> bool:
    """True only if at least one attached record has an accepted document kind."""
    accepted = ruleset.check_record.accepted_document_kinds
    return any(kind in accepted for kind in document_kinds)


def evaluate_check_record(facts: InvoiceFacts, ruleset: Ruleset) -> RuleResult:
    cfg = ruleset.check_record
    if not cfg.enabled:
        return RuleResult(R3, "DISABLED", reason="rule_disabled")
    if facts.grand_total_fils is None:
        return RuleResult(R3, "NOT_EVALUABLE", reason="grand_total_missing")
    if type(facts.check_record_attached) is not bool:
        return RuleResult(R3, "NOT_EVALUABLE", reason="check_record_fact_unavailable")
    try:
        validate_money_fils(facts.grand_total_fils, "grand_total_fils")
    except ValueError:
        return RuleResult(R3, "NOT_EVALUABLE", reason="invalid_grand_total")

    requires_record = facts.grand_total_fils >= cfg.threshold_fils
    computed = {
        "grand_total_fils": facts.grand_total_fils,
        "threshold_fils": cfg.threshold_fils,
        "requires_record": requires_record,
        "check_record_attached": facts.check_record_attached,
    }
    if not requires_record or facts.check_record_attached:
        return RuleResult(R3, "PASS", facts=computed)

    finding = FindingCandidate(
        rule_id=R3,
        severity=ruleset.severity_map["missing_large_purchase_record"],
        field_key="check_record",
        message="A supporting record is expected for this purchase amount but none is attached.",
        message_template_id="r3.missing_large_purchase_record",
        evidence=computed,
        source_ref=cfg.source_ref,
        ruleset_version=ruleset.version,
    )
    return RuleResult(R3, "FINDING", (finding,), computed)
