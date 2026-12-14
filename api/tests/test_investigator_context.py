import pytest

from app.schemas.agent import FindingScope
from app.services.investigator_context import build_context, rule_fact_values


def scope(rule: str) -> FindingScope:
    return FindingScope(
        client_id="c1", batch_id="b1", invoice_id="i1", finding_id="f1",
        rule_id=rule, ruleset_version="v1",  # type: ignore[arg-type]
    )


def test_r2_vat_total_mismatch_maps_stated_and_expected() -> None:
    evidence = {"mismatch_field": "totals.total_vat_fils", "extracted_fils": 500,
                "recomputed_fils": 450}
    assert rule_fact_values("R2_VAT_ARITHMETIC", "totals.total_vat_fils", evidence) == {
        "stated_vat": 500, "expected_vat": 450}


def test_r2_other_mismatch_fields_yield_no_vat_facts() -> None:
    evidence = {"mismatch_field": "totals.subtotal_fils", "extracted_fils": 1, "recomputed_fils": 2}
    assert rule_fact_values("R2_VAT_ARITHMETIC", "totals.subtotal_fils", evidence) == {}


def test_r1_trn_gap_is_uncertain_not_missing() -> None:
    evidence = {"field_key": "supplier.trn", "field_state": "extraction_gap",
                "source_document_absence_confirmed": False}
    assert rule_fact_values("R1_REQUIRED_DETAILS", "supplier.trn", evidence) == {
        "supplier_trn_status": "uncertain"}


@pytest.mark.parametrize("field", ["invoice_number", "invoice_date", "buyer.name",
                                   "totals.grand_total_fils"])
def test_r1_other_extraction_gap_never_maps_missing_field(field: str) -> None:
    evidence = {"field_key": field, "field_state": "extraction_gap",
                "source_document_absence_confirmed": False}
    assert rule_fact_values("R1_REQUIRED_DETAILS", field, evidence) == {}


def test_r1_untyped_trn_gap_yields_no_facts() -> None:
    evidence = {"field_key": "supplier.trn", "source_document_absence_confirmed": False}
    assert rule_fact_values("R1_REQUIRED_DETAILS", "supplier.trn", evidence) == {}


def test_r3_maps_attachment_and_threshold() -> None:
    evidence = {"check_record_attached": False, "requires_record": True}
    assert rule_fact_values("R3_CHECK_RECORD", "check_record", evidence) == {
        "check_record_attached": False, "purchase_threshold_met": True}


def test_r4_single_candidate_only() -> None:
    one = {"candidates": [{"candidate_invoice_id": "i2"}]}
    two = {"candidates": [{"candidate_invoice_id": "i2"}, {"candidate_invoice_id": "i3"}]}
    assert rule_fact_values("R4_POSSIBLE_DUPLICATE", "invoice_number", one) == {
        "possible_duplicate": True, "candidate_invoice_ref": "i2"}
    assert rule_fact_values("R4_POSSIBLE_DUPLICATE", "invoice_number", two) == {}


def test_malformed_evidence_yields_no_facts() -> None:
    assert rule_fact_values("R3_CHECK_RECORD", "check_record", {"requires_record": "yes"}) == {}
    assert rule_fact_values("R2_VAT_ARITHMETIC", "totals.total_vat_fils", {}) == {}


def test_context_facts_are_rule_sourced_and_scoped() -> None:
    s = scope("R3_CHECK_RECORD")
    ctx = build_context(s, {"check_record_attached": False, "requires_record": True},
                        "check_record")
    assert {f.role for f in ctx.facts} == {"check_record_attached", "purchase_threshold_met"}
    assert all(f.source == "rule" and f.scope == s for f in ctx.facts)
