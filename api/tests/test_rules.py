from dataclasses import replace
from datetime import date
from decimal import Decimal

from app.rules.check_record import derive_check_record_attached, evaluate_check_record
from app.rules.duplicate import InvoiceIdentity, evaluate_possible_duplicate, find_duplicates
from app.rules.engine import collect_findings, evaluate_invoice
from app.rules.required_details import evaluate_required_details
from app.rules.ruleset import load_ruleset
from app.rules.types import R1, R2, R3, R4, InvoiceFacts
from app.rules.vat_arithmetic import evaluate_vat_arithmetic
from app.services.arithmetic import LineItem
from app.services.normalization import supplier_key

RS = load_ruleset()
LINE = LineItem(quantity=Decimal(1), unit_price_fils=100000, vat_rate=Decimal(5))  # VAT 5000


def clean_facts(**overrides: object) -> InvoiceFacts:
    base = InvoiceFacts(
        invoice_number="INV-001", invoice_date=date(2026, 12, 1),
        supplier_name="Acme LLC", supplier_trn="100123456700003",
        buyer_name="Buyer LLC", buyer_trn="100765432100003",
        line_items=(LINE,), subtotal_fils=100000, total_vat_fils=5000, grand_total_fils=105000,
    )
    return replace(base, **overrides)  # type: ignore[arg-type]


def ident(iid: str, client: str = "c1", key: str | None = "trn:1", number: str | None = "INV-1",
          day: date | None = date(2026, 12, 1), total: int | None = 105000, **kw: object) -> InvoiceIdentity:
    return InvoiceIdentity(iid, client, key, number, day, total, **kw)  # type: ignore[arg-type]


# ---- ruleset ----
def test_ruleset_is_provisional_fixture() -> None:
    assert RS.status == "provisional" and RS.version.startswith("demo-provisional")


# ---- R1 ----
def test_r1_pass_on_complete_invoice() -> None:
    assert evaluate_required_details(clean_facts(), RS).outcome == "PASS"


def test_r1_missing_tin_high_other_medium() -> None:
    result = evaluate_required_details(clean_facts(supplier_trn=None, buyer_trn=" ", invoice_number=""), RS)
    by_field = {f.field_key: f.severity for f in result.findings}
    assert by_field == {"invoice_number": "MEDIUM", "supplier.trn": "HIGH", "buyer.trn": "HIGH"}
    assert all(f.rule_id == R1 and f.ruleset_version == RS.version and f.source_ref for f in result.findings)


def test_r1_zero_money_is_present() -> None:
    assert evaluate_required_details(clean_facts(total_vat_fils=0), RS).outcome == "PASS"
    assert evaluate_required_details(clean_facts(total_vat_fils=None), RS).findings[0].field_key == "totals.total_vat_fils"


# ---- R2 ----
def test_r2_pass_and_tolerance_boundary() -> None:
    assert evaluate_vat_arithmetic(clean_facts(), RS).outcome == "PASS"
    assert evaluate_vat_arithmetic(clean_facts(total_vat_fils=5001), RS).outcome == "PASS"  # = tolerance
    assert evaluate_vat_arithmetic(clean_facts(total_vat_fils=4999), RS).outcome == "PASS"
    assert evaluate_vat_arithmetic(clean_facts(total_vat_fils=5002), RS).outcome == "FINDING"


def test_r2_faithfully_extracted_wrong_vat_reaches_finding() -> None:
    result = evaluate_vat_arithmetic(clean_facts(total_vat_fils=6000), RS)
    finding = result.findings[0]
    assert finding.severity == "HIGH" and finding.field_key == "totals.total_vat_fils"
    assert finding.evidence["extracted_total_vat_fils"] == 6000  # source preserved
    assert finding.evidence["recomputed_total_vat_fils"] == 5000


def test_r2_unreliable_or_missing_values_are_not_evaluable_not_zero() -> None:
    unreadable_line = LineItem(quantity=Decimal(1), unit_price_fils=None, vat_rate=Decimal(5))
    r = evaluate_vat_arithmetic(clean_facts(line_items=(LINE, unreadable_line)), RS)
    assert r.outcome == "NOT_EVALUABLE" and not r.findings
    assert evaluate_vat_arithmetic(clean_facts(total_vat_fils=None), RS).outcome == "NOT_EVALUABLE"
    assert evaluate_vat_arithmetic(clean_facts(line_items=()), RS).outcome == "NOT_EVALUABLE"


# ---- R3 ----
def test_r3_boundary_is_inclusive() -> None:
    below = clean_facts(grand_total_fils=999999)
    at = clean_facts(grand_total_fils=1000000)
    assert evaluate_check_record(below, RS).outcome == "PASS"
    assert evaluate_check_record(at, RS).outcome == "FINDING"
    assert evaluate_check_record(at, RS).findings[0].severity == "MEDIUM"


def test_r3_attached_record_passes_and_unknown_total_not_evaluable() -> None:
    assert evaluate_check_record(clean_facts(grand_total_fils=2000000, check_record_attached=True), RS).outcome == "PASS"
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
    assert find_duplicates(ident("a"), [ident("b")], RS)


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
    assert find_duplicates(ident("a", day=None, total=None), [ident("b", day=None, total=None)], RS) == []
    # number+total match, date differs: 0.8 / 1.0 < 0.90
    assert find_duplicates(ident("a"), [ident("b", day=date(2026, 12, 2))], RS) == []
    # date unknown on one side: comparable = number+total, both match -> 1.0
    assert find_duplicates(ident("a"), [ident("b", day=None)], RS)
    # number+date only (weight 0.6): one mismatch fails
    assert find_duplicates(ident("a", total=None), [ident("b", number="INV-9")], RS) == []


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
    subject = InvoiceIdentity("a", "c1", key, facts.invoice_number, facts.invoice_date, facts.grand_total_fils)
    twin = InvoiceIdentity("b", "c1", key, facts.invoice_number, facts.invoice_date, facts.grand_total_fils)
    results = evaluate_invoice(facts, subject, [twin], RS)
    assert [r.rule_id for r in results] == [R1, R2, R3, R4]
    assert [r.outcome for r in results] == ["FINDING"] * 4
    assert len(collect_findings(results)) == 4
    assert all(f.ruleset_version == RS.version and f.source_ref for f in collect_findings(results))
