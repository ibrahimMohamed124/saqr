"""R2_VAT_ARITHMETIC — recomputed VAT vs extracted VAT total (pure, integer fils).

Extraction reliability is decided upstream. This rule evaluates the values it is given
and never rewrites them. Unknown inputs yield NOT_EVALUABLE, never a guessed number.
"""

from __future__ import annotations

from app.rules.ruleset import Ruleset
from app.rules.types import R2, FindingCandidate, InvoiceFacts, RuleResult
from app.services.arithmetic import recompute_invoice, within_tolerance


def evaluate_vat_arithmetic(facts: InvoiceFacts, ruleset: Ruleset) -> RuleResult:
    cfg = ruleset.vat_arithmetic
    if not cfg.enabled:
        return RuleResult(R2, "DISABLED", reason="rule_disabled")
    if facts.total_vat_fils is None:
        return RuleResult(R2, "NOT_EVALUABLE", reason="extracted_total_vat_missing")

    recomputation = recompute_invoice(facts.line_items)
    if not recomputation.complete or recomputation.vat_total_fils is None:
        return RuleResult(R2, "NOT_EVALUABLE", reason="line_items_not_recomputable")

    recomputed_vat = recomputation.vat_total_fils
    difference = facts.total_vat_fils - recomputed_vat
    computed = {
        "extracted_total_vat_fils": facts.total_vat_fils,
        "recomputed_total_vat_fils": recomputed_vat,
        "difference_fils": difference,
        "tolerance_fils": cfg.tolerance_fils,
        # Comparison evidence only; no separate finding is created for these.
        "extracted_subtotal_fils": facts.subtotal_fils,
        "recomputed_subtotal_fils": recomputation.subtotal_fils,
        "extracted_grand_total_fils": facts.grand_total_fils,
        "expected_grand_total_fils": recomputation.subtotal_fils + recomputed_vat
        if recomputation.subtotal_fils is not None
        else None,
        "lines": [
            {"index": r.index, "taxable_fils": r.taxable_fils, "vat_fils": r.vat_fils,
             "taxable_source": r.taxable_source}
            for r in recomputation.lines
        ],
    }
    if within_tolerance(facts.total_vat_fils, recomputed_vat, cfg.tolerance_fils):
        return RuleResult(R2, "PASS", facts=computed)

    finding = FindingCandidate(
        rule_id=R2,
        severity=ruleset.severity_map["vat_total_mismatch"],  # type: ignore[arg-type]
        field_key="totals.total_vat_fils",
        message="The VAT total does not match the VAT recomputed from the line items.",
        message_template_id="r2.vat_total_mismatch",
        evidence=computed,
        source_ref=cfg.source_ref,
        ruleset_version=ruleset.version,
    )
    return RuleResult(R2, "FINDING", (finding,), computed)
