"""Deterministic rule engine: runs R1-R4 and returns results. No LLM, no I/O."""

from __future__ import annotations

from collections.abc import Iterable

from app.rules.check_record import evaluate_check_record
from app.rules.duplicate import InvoiceIdentity, evaluate_possible_duplicate
from app.rules.required_details import evaluate_required_details
from app.rules.ruleset import Ruleset
from app.rules.types import FindingCandidate, InvoiceFacts, RuleResult
from app.rules.vat_arithmetic import evaluate_vat_arithmetic


def evaluate_invoice(
    facts: InvoiceFacts,
    subject: InvoiceIdentity,
    retained_invoices: Iterable[InvoiceIdentity],
    ruleset: Ruleset,
) -> list[RuleResult]:
    """Evaluate R1-R4 in fixed order. `retained_invoices` is the caller's same-client pool."""
    return [
        evaluate_required_details(facts, ruleset),
        evaluate_vat_arithmetic(facts, ruleset),
        evaluate_check_record(facts, ruleset),
        evaluate_possible_duplicate(subject, retained_invoices, ruleset),
    ]


def collect_findings(results: Iterable[RuleResult]) -> list[FindingCandidate]:
    return [finding for result in results for finding in result.findings]
