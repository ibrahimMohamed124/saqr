import json
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

import pytest
import yaml
from sqlalchemy import UniqueConstraint

from app.integrations.ocr_tesseract import OCRPage, OCRWord
from app.models.finding import InvoiceFinding
from app.rules.check_record import derive_check_record_attached, evaluate_check_record
from app.rules.duplicate import (
    InvoiceIdentity,
    evaluate_possible_duplicate,
    find_duplicates,
    score_pair,
)
from app.rules.engine import collect_findings, evaluate_invoice
from app.rules.required_details import evaluate_required_details
from app.rules.ruleset import DEFAULT_RULESET_PATH, load_ruleset, parse_ruleset
from app.rules.types import R1, R2, R3, R4, InvoiceFacts, R2Readiness
from app.rules.vat_arithmetic import evaluate_vat_arithmetic
from app.schemas.extraction import InvoiceExtraction, InvoiceLine
from app.services.arithmetic import LineItem
from app.services.extraction_reliability import assess_reliability
from app.services.field_alignment import observe_fields
from app.services.normalization import supplier_key
from app.services.rule_facts import project_rule_facts

RS = load_ruleset()
LINE = LineItem(quantity=Decimal(1), unit_price_fils=100000, vat_rate=Decimal(5))  # VAT 5000


@dataclass(frozen=True)
class ExplicitReadiness:
    r2_ready: bool
    policy_version: str = "test-source-gate-v1"


READY = ExplicitReadiness(True)


def evaluate_r2(facts: InvoiceFacts, ruleset=RS, readiness=READY):
    return evaluate_vat_arithmetic(facts, ruleset, readiness=readiness)


def clean_facts(**overrides: object) -> InvoiceFacts:
    base = InvoiceFacts(
        invoice_number="INV-001",
        invoice_date=date(2026, 12, 1),
        supplier_name="Acme LLC",
        supplier_trn="100123456700003",
        buyer_name="Buyer LLC",
        buyer_trn="100765432100003",
        line_items=(LINE,),
        subtotal_fils=100000,
        total_vat_fils=5000,
        grand_total_fils=105000,
        check_record_attached=False,
    )
    return replace(base, **overrides)  # type: ignore[arg-type]


def ident(
    iid: str,
    client: str = "c1",
    key: str | None = "trn:1",
    number: str | None = "INV-1",
    day: date | None = date(2026, 12, 1),
    total: int | None = 105000,
    **kw: object,
) -> InvoiceIdentity:
    kw.setdefault("extraction_complete", True)
    return InvoiceIdentity(iid, client, key, number, day, total, **kw)  # type: ignore[arg-type]


# ---- ruleset ----
def test_ruleset_is_provisional_fixture_and_not_an_approved_fta_policy() -> None:
    assert RS.status == "provisional" and RS.version.startswith("demo-provisional")
    assert RS.required_details.source_ref == "PENDING_FTA_LEGAL_REVIEW"
    assert RS.check_record.source_ref == "PENDING_FTA_LEGAL_REVIEW"
    assert RS.check_record.threshold_fils == 1_000_000  # engineering fixture, not legal approval


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("money", "rounding"), "ROUND_DOWN"),
        (("checks", "vat_arithmetic", "rounding"), "ROUND_DOWN"),
        (("checks", "vat_arithmetic", "tolerance_fils"), -1),
        (("checks", "vat_arithmetic", "enabled"), "false"),
        (("checks", "check_record", "comparison"), "greater_than"),
        (("checks", "check_record", "threshold_fils"), -1),
        (("checks", "possible_duplicate", "scope"), "same_batch"),
        (("checks", "possible_duplicate", "match_threshold"), 1.1),
        (("checks", "possible_duplicate", "minimum_comparable_signals"), 4),
        (("checks", "possible_duplicate", "weights", "invoice_number"), -0.1),
        (("severity_map", "vat_total_mismatch"), "LOW"),
        (("severity_map", "missing_required_detail"), []),
    ],
)
def test_ruleset_rejects_invalid_policy_values(path: tuple[str, ...], value: object) -> None:
    data = yaml.safe_load(DEFAULT_RULESET_PATH.read_text(encoding="utf-8"))
    cursor = data
    for key in path[:-1]:
        cursor = cursor[key]
    cursor[path[-1]] = value
    with pytest.raises(ValueError, match="Invalid ruleset"):
        parse_ruleset(data)


def test_ruleset_freezes_nested_policy_maps() -> None:
    with pytest.raises(TypeError):
        RS.possible_duplicate.weights["invoice_number"] = Decimal("0.2")  # type: ignore[index]
    with pytest.raises(TypeError):
        RS.severity_map["vat_total_mismatch"] = "MEDIUM"  # type: ignore[index]


# ---- R1 ----
def test_r1_pass_on_complete_invoice() -> None:
    assert evaluate_required_details(clean_facts(), RS).outcome == "PASS"


def test_r1_missing_tin_high_other_medium() -> None:
    result = evaluate_required_details(
        clean_facts(supplier_trn=None, buyer_trn=" ", invoice_number=""), RS
    )
    by_field = {f.field_key: f.severity for f in result.findings}
    assert by_field == {"invoice_number": "MEDIUM", "supplier.trn": "HIGH", "buyer.trn": "HIGH"}
    assert all(
        f.rule_id == R1 and f.ruleset_version == RS.version and f.source_ref
        for f in result.findings
    )
    assert all("not available in extracted data" in finding.message for finding in result.findings)
    assert all(
        finding.evidence["field_state"] == "extraction_gap"
        and finding.evidence["source_document_absence_confirmed"] is False
        and finding.evidence["severity_policy_status"] == "provisional"
        for finding in result.findings
    )
    assert {
        finding.field_key: finding.evidence["severity_policy_key"] for finding in result.findings
    } == {
        "invoice_number": "missing_required_detail",
        "supplier.trn": "missing_required_tax_identifier",
        "buyer.trn": "missing_required_tax_identifier",
    }


def test_r1_null_trn_is_not_asserted_absent_from_source() -> None:
    result = evaluate_required_details(clean_facts(supplier_trn=None), RS)
    finding = next(item for item in result.findings if item.field_key == "supplier.trn")
    assert finding.message == (
        "Required detail 'supplier.trn' is not available in extracted data; "
        "verify the source document."
    )
    assert finding.evidence["source_document_absence_confirmed"] is False


def test_r1_available_extracted_field_passes() -> None:
    assert evaluate_required_details(clean_facts(supplier_trn="100123456700003"), RS).outcome == (
        "PASS"
    )


def test_r1_unknown_and_conflicting_a03_observations_are_not_source_absence() -> None:
    unknown = extracted_invoice().model_copy(
        update={
            "supplier": extracted_invoice().supplier.model_copy(update={"trn": None}),
        }
    )
    unknown_observation = next(
        field
        for field in observe_fields(unknown, (OCRPage(0, 1000, 800, ()),), min_confidence=80)
        if field.field_key == "supplier.trn"
    )
    assert unknown_observation.status == "missing"
    unknown_facts = project_rule_facts(unknown, RS, check_record_document_kinds=[])
    unknown_result = evaluate_required_details(unknown_facts, RS)
    unknown_finding = next(
        item for item in unknown_result.findings if item.field_key == "supplier.trn"
    )
    assert unknown_finding.evidence["field_state"] == "extraction_gap"
    assert unknown_finding.evidence["source_document_absence_confirmed"] is False

    candidate = extracted_invoice()
    unobserved = next(
        field
        for field in observe_fields(candidate, (OCRPage(0, 1000, 800, ()),), min_confidence=80)
        if field.field_key == "supplier.trn"
    )
    assert unobserved.status == "not_observed"
    candidate_facts = project_rule_facts(candidate, RS, check_record_document_kinds=[])
    unobserved_result = evaluate_required_details(candidate_facts, RS)
    assert all(item.field_key != "supplier.trn" for item in unobserved_result.findings)

    conflicting_page = reliability_ocr(["Supplier TRN: 100999999900009"])
    conflict = next(
        field
        for field in observe_fields(candidate, (conflicting_page,), min_confidence=80)
        if field.field_key == "supplier.trn"
    )
    assert conflict.status == "conflict"
    conflict_facts = project_rule_facts(candidate, RS, check_record_document_kinds=[])
    conflict_result = evaluate_required_details(conflict_facts, RS)
    assert all(item.field_key != "supplier.trn" for item in conflict_result.findings)


def test_r1_zero_money_is_present() -> None:
    assert evaluate_required_details(clean_facts(total_vat_fils=0), RS).outcome == "PASS"
    assert (
        evaluate_required_details(clean_facts(total_vat_fils=None), RS).findings[0].field_key
        == "totals.total_vat_fils"
    )


# ---- R2 ----
def test_r2_pass_and_tolerance_boundary() -> None:
    assert evaluate_r2(clean_facts(), RS).outcome == "PASS"
    assert evaluate_r2(clean_facts(total_vat_fils=5001), RS).outcome == "PASS"  # = tolerance
    assert evaluate_r2(clean_facts(total_vat_fils=4999), RS).outcome == "PASS"
    assert evaluate_r2(clean_facts(total_vat_fils=5002), RS).outcome == "FINDING"


@pytest.mark.parametrize(
    ("field", "expected"),
    [
        ("subtotal_fils", 100000),
        ("total_vat_fils", 5000),
        ("grand_total_fils", 105000),
    ],
)
def test_r2_positive_and_negative_tolerance_are_inclusive(field: str, expected: int) -> None:
    assert evaluate_r2(clean_facts(**{field: expected + 1}), RS).outcome == "PASS"
    assert evaluate_r2(clean_facts(**{field: expected - 1}), RS).outcome == "PASS"
    assert evaluate_r2(clean_facts(**{field: expected + 2}), RS).outcome == "FINDING"
    assert evaluate_r2(clean_facts(**{field: expected - 2}), RS).outcome == "FINDING"


def test_r2_faithfully_extracted_wrong_vat_reaches_finding() -> None:
    result = evaluate_r2(clean_facts(total_vat_fils=6000), RS)
    finding = result.findings[0]
    assert finding.severity == "HIGH" and finding.field_key == "totals.total_vat_fils"
    assert finding.evidence["extracted_total_vat_fils"] == 6000  # source preserved
    assert finding.evidence["recomputed_total_vat_fils"] == 5000


def test_r2_unreliable_or_missing_values_are_not_evaluable_not_zero() -> None:
    unreadable_line = LineItem(quantity=Decimal(1), unit_price_fils=None, vat_rate=Decimal(5))
    r = evaluate_r2(clean_facts(line_items=(LINE, unreadable_line)), RS)
    assert r.outcome == "NOT_EVALUABLE" and not r.findings
    assert evaluate_r2(clean_facts(total_vat_fils=None), RS).outcome == "NOT_EVALUABLE"
    assert evaluate_r2(clean_facts(line_items=()), RS).outcome == "NOT_EVALUABLE"


def test_r2_missing_readiness_object_fails_closed() -> None:
    result = evaluate_vat_arithmetic(clean_facts(), RS, readiness=None)  # type: ignore[arg-type]
    assert result.outcome == "NOT_EVALUABLE"
    assert result.reason == "source_evidence_gate_unavailable"


def test_engine_requires_explicit_r2_readiness_argument() -> None:
    with pytest.raises(TypeError, match="r2_readiness"):
        evaluate_invoice(clean_facts(), ident("subject"), [], RS)  # type: ignore[call-arg]


@pytest.mark.parametrize(
    "facts",
    [
        {"subtotal_fils": -1},
        {"total_vat_fils": True},
        {"grand_total_fils": 1.5},
        {"line_items": (LineItem(taxable_amount_fils=-1, vat_rate=Decimal(5)),)},
        {"line_items": (LineItem(taxable_amount_fils=100, vat_rate=Decimal("NaN")),)},
    ],
)
def test_r2_rejects_invalid_money_and_numeric_values(facts: dict[str, object]) -> None:
    result = evaluate_r2(clean_facts(**facts), RS)
    assert result.outcome == "NOT_EVALUABLE"
    assert not result.findings
    assert result.reason == "invalid_arithmetic_input"


# ---- R3 ----
def test_r3_boundary_is_inclusive() -> None:
    below = clean_facts(grand_total_fils=999999)
    at = clean_facts(grand_total_fils=1000000)
    above = clean_facts(grand_total_fils=1000001)
    assert evaluate_check_record(below, RS).outcome == "PASS"
    assert evaluate_check_record(at, RS).outcome == "FINDING"
    assert evaluate_check_record(above, RS).outcome == "FINDING"
    assert evaluate_check_record(at, RS).findings[0].severity == "MEDIUM"


def test_r3_requires_service_derived_check_record_fact() -> None:
    result = evaluate_check_record(replace(clean_facts(), check_record_attached=None), RS)
    assert result.outcome == "NOT_EVALUABLE"
    assert result.reason == "check_record_fact_unavailable"


def test_r3_attached_record_passes_and_unknown_total_not_evaluable() -> None:
    assert (
        evaluate_check_record(
            clean_facts(grand_total_fils=2000000, check_record_attached=True), RS
        ).outcome
        == "PASS"
    )
    assert evaluate_check_record(clean_facts(grand_total_fils=None), RS).outcome == "NOT_EVALUABLE"


def test_r3_only_accepted_kinds_count() -> None:
    assert derive_check_record_attached(["purchase_verification_record"], RS)
    assert not derive_check_record_attached(["generic_attachment"], RS)
    assert not derive_check_record_attached([], RS)


# ---- R4 ----
def test_r4_cross_batch_match_and_scores() -> None:
    subject = ident("new")
    matches = find_duplicates(subject, [ident("old")], RS)
    assert [m.invoice_id for m in matches] == ["old"] and matches[0].score == Decimal(1)


def test_r4_same_batch_siblings_are_candidates() -> None:
    # Sibling invoice resources are never excluded just for sharing a batch/request.
    assert find_duplicates(ident("a", batch_id="batch-1"), [ident("b", batch_id="batch-1")], RS)


def test_r4_cross_batch_candidates_are_retained() -> None:
    assert find_duplicates(ident("a", batch_id="batch-1"), [ident("b", batch_id="batch-2")], RS)


def test_r4_omitted_subject_completeness_is_not_evaluable() -> None:
    subject = InvoiceIdentity("subject", "c1", "trn:1", "INV-1", date(2026, 12, 1), 105000)
    assert subject.extraction_complete is None
    assert find_duplicates(subject, [ident("candidate")], RS) == []
    result = evaluate_possible_duplicate(subject, [ident("candidate")], RS)
    assert result.outcome == "NOT_EVALUABLE"
    assert result.reason == "subject_extraction_incomplete"


def test_r4_incomplete_retained_candidates_are_excluded() -> None:
    subject = ident("subject")
    omitted = InvoiceIdentity("omitted", "c1", "trn:1", "INV-1", date(2026, 12, 1), 105000)
    incomplete = ident("incomplete", extraction_complete=False)
    complete = ident("complete")
    assert omitted.extraction_complete is None
    assert score_pair(subject, omitted, RS) is None
    assert [
        match.invoice_id for match in find_duplicates(subject, [omitted, incomplete, complete], RS)
    ] == ["complete"]


@pytest.mark.parametrize("invalid_total", [-1, 105000.5, True])
def test_r4_invalid_subject_grand_total_fails_closed(invalid_total: object) -> None:
    subject = ident("subject", total=invalid_total)  # type: ignore[arg-type]
    assert score_pair(subject, ident("candidate"), RS) is None
    assert find_duplicates(subject, [ident("candidate")], RS) == []
    result = evaluate_possible_duplicate(subject, [ident("candidate")], RS)
    assert result.outcome == "NOT_EVALUABLE"
    assert result.reason == "invalid_subject_grand_total"


@pytest.mark.parametrize("invalid_total", [-1, 105000.5, True])
def test_r4_invalid_retained_grand_totals_are_skipped(invalid_total: object) -> None:
    subject = ident("subject")
    malformed = ident("malformed", total=invalid_total)  # type: ignore[arg-type]
    valid = ident("valid")
    assert score_pair(subject, malformed, RS) is None
    assert [match.invoice_id for match in find_duplicates(subject, [malformed, valid], RS)] == [
        "valid"
    ]


def test_r4_none_grand_total_is_an_unavailable_signal() -> None:
    subject = ident("subject", total=None)
    candidate = ident("candidate", total=None)
    match = score_pair(subject, candidate, RS)
    assert match is not None
    assert match.compared_fields == ("invoice_number", "invoice_date")
    assert find_duplicates(subject, [candidate], RS) == [match]
    assert evaluate_possible_duplicate(subject, [candidate], RS).outcome == "FINDING"


def test_r4_excludes_self_replays_other_clients_deleted_incomplete_null_keys() -> None:
    subject = ident("a")
    pool = [
        ident("a"),  # self / idempotent replay of same resource
        ident("x", client="c2"),
        ident("y", deleted=True),
        ident("z", extraction_complete=False),
        ident("k", key=None),
        ident("other-supplier", key="trn:2"),
    ]
    assert find_duplicates(subject, pool, RS) == []
    assert find_duplicates(ident("n", key=None), [ident("m", key=None)], RS) == []


def test_r4_needs_two_comparable_signals_and_threshold() -> None:
    assert (
        find_duplicates(ident("a", day=None, total=None), [ident("b", day=None, total=None)], RS)
        == []
    )
    # number+total match, date differs: 0.8 / 1.0 < 0.90
    assert find_duplicates(ident("a"), [ident("b", day=date(2026, 12, 2))], RS) == []
    # date unknown on one side: comparable = number+total, both match -> 1.0
    assert find_duplicates(ident("a"), [ident("b", day=None)], RS)
    # number+date only (weight 0.6): one mismatch fails
    assert find_duplicates(ident("a", total=None), [ident("b", number="INV-9")], RS) == []


def test_r4_threshold_boundary_accepts_exact_configured_score() -> None:
    weights = {
        "invoice_number": Decimal("0.5"),
        "invoice_date": Decimal("0.4"),
        "grand_total_fils": Decimal("0.1"),
    }
    adjusted = replace(
        RS,
        possible_duplicate=replace(RS.possible_duplicate, weights=weights),
    )
    match = find_duplicates(ident("subject"), [ident("candidate", total=999)], adjusted)
    assert len(match) == 1
    assert match[0].score == Decimal("0.9")


def test_r4_number_normalization_arabic_digits() -> None:
    assert find_duplicates(ident("a", number="INV-١"), [ident("b", number=" inv-1 ")], RS)


def test_r4_finding_shape_and_ordering() -> None:
    subject = ident("a")
    result = evaluate_possible_duplicate(subject, [ident("c"), ident("b")], RS)
    finding = result.findings[0]
    assert finding.rule_id == R4 and finding.severity == "MEDIUM"
    assert [c["candidate_invoice_id"] for c in finding.evidence["candidates"]] == ["b", "c"]
    assert finding.evidence["candidates"][0]["compared_fields"]
    assert "fraud" not in finding.message.lower()
    assert evaluate_possible_duplicate(ident("n", key=None), [], RS).outcome == "NOT_EVALUABLE"


def test_r4_rerun_is_deterministic_and_never_matches_itself() -> None:
    subject = ident("a")
    first = evaluate_possible_duplicate(subject, [ident("a"), ident("b")], RS)
    second = evaluate_possible_duplicate(subject, [ident("a"), ident("b")], RS)
    assert first == second
    assert [c["candidate_invoice_id"] for c in first.findings[0].evidence["candidates"]] == ["b"]


# ---- engine ----
def test_engine_runs_all_four_rules_in_order_and_collects_findings() -> None:
    facts = clean_facts(supplier_trn=None, total_vat_fils=6000, grand_total_fils=1500000)
    key = supplier_key(facts.supplier_trn, facts.supplier_name)
    subject = InvoiceIdentity(
        "a",
        "c1",
        key,
        facts.invoice_number,
        facts.invoice_date,
        facts.grand_total_fils,
        extraction_complete=True,
    )
    twin = InvoiceIdentity(
        "b",
        "c1",
        key,
        facts.invoice_number,
        facts.invoice_date,
        facts.grand_total_fils,
        extraction_complete=True,
    )
    results = evaluate_invoice(facts, subject, [twin], RS, r2_readiness=READY)
    assert [r.rule_id for r in results] == [R1, R2, R3, R4]
    assert [r.outcome for r in results] == ["FINDING"] * 4
    findings = collect_findings(results)
    assert len(findings) == 5
    json.dumps([finding.evidence for finding in findings])

    r2_findings = [finding for finding in findings if finding.rule_id == R2]
    assert [finding.field_key for finding in r2_findings] == [
        "totals.total_vat_fils",
        "totals.grand_total_fils",
    ]
    assert all(f.ruleset_version == RS.version and f.source_ref for f in collect_findings(results))


def test_r2_templates_and_field_keys_fit_finding_uniqueness_per_attempt() -> None:
    result = evaluate_r2(
        clean_facts(subtotal_fils=100002, total_vat_fils=6000, grand_total_fils=105002), RS
    )
    assert [finding.field_key for finding in result.findings] == [
        "totals.subtotal_fils",
        "totals.total_vat_fils",
        "totals.grand_total_fils",
    ]
    assert [finding.message_template_id for finding in result.findings] == [
        "r2.subtotal_mismatch",
        "r2.vat_total_mismatch",
        "r2.grand_total_mismatch",
    ]
    constraint = next(
        item
        for item in InvoiceFinding.__table__.constraints
        if isinstance(item, UniqueConstraint)
        and item.name == "uq_invoice_findings_attempt_rule_field"
    )
    assert list(constraint.columns.keys()) == ["invoice_id", "rule_id", "field_key", "attempt_id"]


def test_r2_detects_subtotal_mismatch() -> None:
    result = evaluate_r2(clean_facts(subtotal_fils=100002), RS)

    assert result.outcome == "FINDING"
    assert [finding.field_key for finding in result.findings] == ["totals.subtotal_fils"]
    assert result.findings[0].evidence["extracted_fils"] == 100002
    assert result.findings[0].evidence["recomputed_fils"] == 100000


def test_r2_detects_grand_total_mismatch() -> None:
    result = evaluate_r2(clean_facts(grand_total_fils=105002), RS)

    assert result.outcome == "FINDING"
    assert [finding.field_key for finding in result.findings] == ["totals.grand_total_fils"]
    assert result.findings[0].evidence["extracted_fils"] == 105002
    assert result.findings[0].evidence["recomputed_fils"] == 105000


def test_r2_reports_multiple_total_mismatches() -> None:
    result = evaluate_r2(
        clean_facts(
            subtotal_fils=100002,
            total_vat_fils=6000,
            grand_total_fils=105005,
        ),
        RS,
    )

    assert result.outcome == "FINDING"
    assert [finding.field_key for finding in result.findings] == [
        "totals.subtotal_fils",
        "totals.total_vat_fils",
        "totals.grand_total_fils",
    ]


def test_r2_missing_any_extracted_total_is_not_evaluable() -> None:
    for field in ("subtotal_fils", "total_vat_fils", "grand_total_fils"):
        result = evaluate_r2(
            clean_facts(**{field: None}),
            RS,
        )

        assert result.outcome == "NOT_EVALUABLE"
        assert result.reason == "extracted_invoice_totals_incomplete"


def extracted_invoice(
    *,
    vat: int | None = 700,
    quantity: float | None = 2.0,
    vat_rate: float | None = 5.0,
) -> InvoiceExtraction:
    return InvoiceExtraction(
        document_label="Tax invoice",
        supplier={"name": "Acme LLC", "address": None, "trn": "100123456700003"},
        buyer={"name": "Buyer LLC", "address": None, "trn": "100765432100003"},
        invoice_number="INV-1",
        invoice_date=date(2026, 12, 1),
        currency="AED",
        line_items=[
            {
                "description": "Office supplies",
                "quantity": quantity,
                "unit_price_fils": 7500,
                "taxable_amount_fils": 15000,
                "vat_rate": vat_rate,
                "vat_amount_fils": vat,
            }
        ],
        subtotal_fils=15000,
        total_vat_fils=vat,
        grand_total_fils=15000 + vat if vat is not None else None,
        source_language="en",
        extraction_warnings=[],
    )


def reliability_ocr(lines: list[str] | None = None) -> OCRPage:
    source_lines = lines or [
        "Invoice No: INV-1",
        "Description Quantity Unit price Taxable amount VAT rate VAT amount",
        "Office supplies 2 75.00 150.00 5% 7.00",
        "Subtotal: AED 150.00",
        "VAT total: AED 7.00",
        "Grand total: AED 157.00",
    ]
    words: list[OCRWord] = []
    in_table = False
    for line_number, row in enumerate(source_lines, 1):
        tokens = row.split()
        if row.startswith("Description "):
            in_table = True
            positions = [30, 260, 360, 400, 500, 550, 680, 720, 840, 880]
            width = 35
        elif in_table and not row.startswith("Subtotal:") and len(tokens) >= 6:
            positions = [30 + index * 60 for index in range(len(tokens) - 5)]
            positions += [260, 380, 525, 700, 860]
            width = 50
        else:
            if row.startswith("Subtotal:"):
                in_table = False
            positions = [index * 60 for index in range(1, len(tokens) + 1)]
            width = 50
        for index, (word, left) in enumerate(zip(tokens, positions, strict=True), 1):
            words.append(
                OCRWord(word, 1, 1, line_number, index, left, line_number * 30, width, 20, 95)
            )
    return OCRPage(0, 1000, 800, tuple(words))


def test_rule_facts_projection_maps_values_and_decimal_float_inputs() -> None:
    extraction = extracted_invoice(quantity=0.1, vat_rate=5.5)
    facts = project_rule_facts(extraction, RS, check_record_document_kinds=["generic_attachment"])
    assert facts.supplier_name == "Acme LLC"
    assert facts.supplier_trn == "100123456700003"
    assert facts.buyer_name == "Buyer LLC"
    assert facts.buyer_trn == "100765432100003"
    assert facts.invoice_number == "INV-1" and facts.invoice_date == date(2026, 12, 1)
    assert facts.line_items == (
        LineItem(
            quantity=Decimal("0.1"),
            unit_price_fils=7500,
            taxable_amount_fils=15000,
            vat_rate=Decimal("5.5"),
            vat_amount_fils=700,
        ),
    )
    assert (facts.subtotal_fils, facts.total_vat_fils, facts.grand_total_fils) == (
        15000,
        700,
        15700,
    )
    assert not facts.check_record_attached


def test_rule_facts_projection_preserves_null_values_and_accepts_record_kind() -> None:
    extraction = extracted_invoice(vat=None, quantity=None, vat_rate=None)
    extraction = extraction.model_copy(
        update={"subtotal_fils": None, "total_vat_fils": None, "grand_total_fils": None}
    )
    facts = project_rule_facts(
        extraction,
        RS,
        check_record_document_kinds=["generic_attachment", "purchase_verification_record"],
    )
    assert facts.line_items[0].quantity is None
    assert facts.line_items[0].vat_rate is None
    assert facts.line_items[0].vat_amount_fils is None
    assert facts.subtotal_fils is facts.total_vat_fils is facts.grand_total_fils is None
    assert facts.check_record_attached


def test_rule_facts_projection_rejects_invalid_money_and_nonfinite_numbers() -> None:
    extraction = extracted_invoice().model_copy(update={"subtotal_fils": -1})
    with pytest.raises(ValueError, match="subtotal_fils"):
        project_rule_facts(extraction, RS, check_record_document_kinds=[])

    invalid_line = InvoiceLine.model_construct(
        description="bad",
        quantity=1.0,
        unit_price_fils=1,
        taxable_amount_fils=1,
        vat_rate=float("inf"),
        vat_amount_fils=0,
    )
    extraction = extracted_invoice().model_copy(update={"line_items": [invalid_line]})
    with pytest.raises(ValueError, match="vat_rate"):
        project_rule_facts(extraction, RS, check_record_document_kinds=[])


def _engine_inputs(
    extraction: InvoiceExtraction,
    *,
    readiness: R2Readiness,
    include_duplicate: bool = True,
):
    facts = project_rule_facts(extraction, RS, check_record_document_kinds=[])
    key = supplier_key(facts.supplier_trn, facts.supplier_name)
    subject = InvoiceIdentity(
        "current",
        "client",
        key,
        facts.invoice_number,
        facts.invoice_date,
        facts.grand_total_fils,
        extraction_complete=True,
    )
    candidate = InvoiceIdentity(
        "retained",
        "client",
        key,
        facts.invoice_number,
        facts.invoice_date,
        facts.grand_total_fils,
        extraction_complete=True,
    )
    retained = [candidate] if include_duplicate else []
    return facts, evaluate_invoice(facts, subject, retained, RS, r2_readiness=readiness)


def test_r2_engine_gate_allows_faithful_source_vat_error_without_rewriting() -> None:
    extraction = extracted_invoice(vat=700)
    before = extraction.model_dump()
    assessment = assess_reliability(extraction, (reliability_ocr(),), min_confidence=80)
    assert assessment.r2_ready
    facts, results = _engine_inputs(extraction, readiness=assessment)
    by_rule = {result.rule_id: result for result in results}
    assert by_rule[R2].outcome == "FINDING"
    assert {finding.field_key for finding in by_rule[R2].findings} == {
        "totals.total_vat_fils",
        "totals.grand_total_fils",
    }
    assert facts.total_vat_fils == 700
    assert extraction.model_dump() == before


def test_r2_engine_gate_blocks_conflicting_extraction_but_runs_other_rules() -> None:
    extraction = extracted_invoice(vat=700)
    # A second, conflicting invoice-level VAT observation makes the source gate fail.
    conflicting = reliability_ocr(
        [
            "Invoice No: INV-1",
            "Description Quantity Unit price Taxable amount VAT rate VAT amount",
            "Office supplies 2 75.00 150.00 5% 7.00",
            "Subtotal: AED 150.00",
            "VAT total: AED 7.00",
            "Grand total: AED 157.00",
            "VAT total: AED 7.50",
        ]
    )
    assessment = assess_reliability(extraction, (conflicting,), min_confidence=80)
    assert not assessment.r2_ready
    _facts, results = _engine_inputs(extraction, readiness=assessment, include_duplicate=False)
    by_rule = {result.rule_id: result for result in results}
    assert by_rule[R1].outcome == "PASS"
    assert by_rule[R2].outcome == "NOT_EVALUABLE"
    assert by_rule[R2].reason == "source_evidence_unreliable"
    assert not by_rule[R2].findings
    assert by_rule[R3].outcome == "PASS"
    assert by_rule[R4].outcome == "PASS"
