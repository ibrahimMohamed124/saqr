"""R4_POSSIBLE_DUPLICATE — same-client, all-batch duplicate candidates (pure).

Contract 26, section 3. Never labels confirmed fraud. Candidates must share a non-null
supplier_key and client_id; at least two comparable signals are required; the score is the
weighted equality over comparable signals (weights renormalized over available signals).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.rules.ruleset import Ruleset
from app.rules.types import R4, FindingCandidate, RuleResult
from app.services.arithmetic import validate_money_fils
from app.services.normalization import normalize_invoice_number

SIGNALS = ("invoice_number", "invoice_date", "grand_total_fils")


@dataclass(frozen=True)
class InvoiceIdentity:
    """Facts of one invoice as seen by R4. supplier_key comes from normalization.supplier_key."""

    invoice_id: str
    client_id: str
    supplier_key: str | None
    invoice_number: str | None
    invoice_date: date | None
    grand_total_fils: int | None
    # Omitted or unknown completeness must not qualify as a duplicate candidate.
    extraction_complete: bool | None = None
    deleted: bool = False  # soft-deleted / test-reset data is never a candidate
    batch_id: str | None = None  # informational; same-batch siblings remain candidates


@dataclass(frozen=True)
class DuplicateMatch:
    invoice_id: str
    score: Decimal
    compared_fields: tuple[str, ...]
    matched_fields: tuple[str, ...]


def _signal_values(identity: InvoiceIdentity) -> dict[str, object | None]:
    return {
        "invoice_number": normalize_invoice_number(identity.invoice_number),
        "invoice_date": identity.invoice_date,
        "grand_total_fils": identity.grand_total_fils,
    }


def _valid_grand_total(value: object) -> bool:
    if value is None:
        return True
    try:
        validate_money_fils(value, "grand_total_fils")
    except ValueError:
        return False
    return True


def score_pair(
    subject: InvoiceIdentity, other: InvoiceIdentity, ruleset: Ruleset
) -> DuplicateMatch | None:
    """Score one pair, or None if fewer than the minimum comparable signals exist."""
    if subject.extraction_complete is not True or other.extraction_complete is not True:
        return None
    if not _valid_grand_total(subject.grand_total_fils) or not _valid_grand_total(
        other.grand_total_fils
    ):
        return None
    cfg = ruleset.possible_duplicate
    a, b = _signal_values(subject), _signal_values(other)
    compared = tuple(s for s in SIGNALS if a[s] is not None and b[s] is not None)
    if len(compared) < cfg.minimum_comparable_signals:
        return None
    matched = tuple(s for s in compared if a[s] == b[s])
    total_weight = sum((cfg.weights[s] for s in compared), Decimal(0))
    matched_weight = sum((cfg.weights[s] for s in matched), Decimal(0))
    if total_weight == 0:
        return None
    return DuplicateMatch(other.invoice_id, matched_weight / total_weight, compared, matched)


def find_duplicates(
    subject: InvoiceIdentity, retained: Iterable[InvoiceIdentity], ruleset: Ruleset
) -> list[DuplicateMatch]:
    """Matches at or above the threshold, best first (ties broken by invoice_id)."""
    cfg = ruleset.possible_duplicate
    if (
        subject.extraction_complete is not True
        or subject.supplier_key is None
        or not _valid_grand_total(subject.grand_total_fils)
    ):
        return []  # incomplete, invalid-amount, or null-identity subjects never match
    matches = []
    for other in retained:
        if (
            other.invoice_id == subject.invoice_id  # self and idempotent replays of it
            or other.client_id != subject.client_id  # never compare across clients
            or other.supplier_key != subject.supplier_key  # also excludes null keys
            or other.deleted
            or other.extraction_complete is not True
            or not _valid_grand_total(other.grand_total_fils)
        ):
            continue
        match = score_pair(subject, other, ruleset)
        if match is not None and match.score >= cfg.match_threshold:
            matches.append(match)
    return sorted(matches, key=lambda m: (-m.score, m.invoice_id))


def evaluate_possible_duplicate(
    subject: InvoiceIdentity, retained: Iterable[InvoiceIdentity], ruleset: Ruleset
) -> RuleResult:
    cfg = ruleset.possible_duplicate
    if not cfg.enabled:
        return RuleResult(R4, "DISABLED", reason="rule_disabled")
    if subject.extraction_complete is not True:
        return RuleResult(R4, "NOT_EVALUABLE", reason="subject_extraction_incomplete")
    if not _valid_grand_total(subject.grand_total_fils):
        return RuleResult(R4, "NOT_EVALUABLE", reason="invalid_subject_grand_total")
    if subject.supplier_key is None:
        return RuleResult(R4, "NOT_EVALUABLE", reason="supplier_identity_unknown")

    matches = find_duplicates(subject, retained, ruleset)
    if not matches:
        return RuleResult(R4, "PASS", facts={"candidates": []})

    candidates = [
        {
            "candidate_invoice_id": m.invoice_id,
            "score": str(m.score.quantize(Decimal("0.0001"))),
            "compared_fields": list(m.compared_fields),
            "matched_fields": list(m.matched_fields),
            "explanation": (
                "Matched on "
                + ", ".join(m.matched_fields)
                + f" out of {', '.join(m.compared_fields)} for the same supplier."
            ),
        }
        for m in matches
    ]
    evidence = {
        "candidates": candidates,
        "match_threshold": str(cfg.match_threshold),
        "scope": cfg.scope,
    }
    finding = FindingCandidate(
        rule_id=R4,
        severity=ruleset.severity_map["possible_duplicate"],
        field_key="invoice_number",
        message="This invoice may duplicate another invoice from the same supplier.",
        message_template_id="r4.possible_duplicate",
        evidence=evidence,
        source_ref=cfg.source_ref,
        ruleset_version=ruleset.version,
    )
    return RuleResult(R4, "FINDING", (finding,), evidence)
