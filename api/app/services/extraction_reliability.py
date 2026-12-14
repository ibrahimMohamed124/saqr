"""Provisional source-evidence gate, not tax validity or invoice lifecycle state."""

import math
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from time import monotonic
from typing import Literal

from app.integrations.llm_provider import ErrorCode, LLMError, VisionPage
from app.integrations.ocr_tesseract import OCRErrorCode, OCRPage, OCRReader
from app.schemas.extraction import InvoiceExtraction
from app.schemas.source_evidence import ReceiptTotalsRead
from app.services.canonical_pages import PageLimits
from app.services.extraction import ExtractionResult, ExtractionService
from app.services.field_alignment import (
    FieldBox,
    FieldObservation,
    TableObservation,
    _money,
    _normalize,
    observe_fields,
    observe_line_table,
    observe_receipt_line_table,
)
from app.services.vision_ocr import read_invoice

RELIABILITY_POLICY_VERSION = "r2-source-gate-v1"
_TOTAL_FIELDS = ("subtotal_fils", "total_vat_fils", "grand_total_fils")
RetryOutcome = Literal[
    "not_needed_or_unsupported", "budget_exhausted", "completed", "failed",
]


@dataclass(frozen=True, slots=True)
class ReliabilityBudget:
    timeout_seconds: float
    max_output_tokens_per_call: int
    max_total_output_tokens: int

    def __post_init__(self) -> None:
        if (
            isinstance(self.timeout_seconds, bool)
            or not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0
            or type(self.max_output_tokens_per_call) is not int
            or self.max_output_tokens_per_call <= 0
            or type(self.max_total_output_tokens) is not int
            or self.max_total_output_tokens < self.max_output_tokens_per_call
        ):
            raise ValueError("Explicit finite reliability budget required")


@dataclass(frozen=True, slots=True)
class ReliabilityIssue:
    field_key: str
    reason: str


@dataclass(frozen=True, slots=True)
class ReliabilityAssessment:
    r2_ready: bool
    fields: tuple[FieldObservation, ...]
    table: TableObservation
    boxes: tuple[FieldBox, ...]
    issues: tuple[ReliabilityIssue, ...]
    retry_fields: tuple[str, ...]
    can_reread: bool
    policy_version: str = RELIABILITY_POLICY_VERSION
    receipt_totals: ReceiptTotalsRead | None = None


_RECEIPT_HEADER = ("vat", "rate", "w/o", "vat", "vat", "val", "with", "vat")
_INVOICE_NUMBER_WARNINGS = frozenset({
    "invoice number missing",
    "invoice number not found",
    "invoice number not detected",
    "no invoice number",
    "no invoice number found",
    "bill number missing",
    "bill number not found",
    "bill missing",
})


def _receipt_totals(
    candidate: InvoiceExtraction, pages: tuple[OCRPage, ...], min_confidence: float,
) -> ReceiptTotalsRead | None:
    if len(pages) != 1 or candidate.currency != "AED":
        return None
    page = pages[0]
    block = page.receipt
    if block is None:
        return None
    if len(block.header) != 8 or len(block.values) != 4 or len(block.total) != 4:
        return None

    header = tuple(
        _normalize(word.text).casefold().replace("val.", "val")
        for word in block.header
    )
    total_tokens = tuple(_normalize(word.text).casefold() for word in block.total)
    all_words = (*block.header, *block.values, *block.total)
    if (
        header != _RECEIPT_HEADER
        or total_tokens[:3] != ("total", "in", "aed")
        or any(
            min(word.left, word.top) < 0
            or min(word.width, word.height) <= 0
            or word.left + word.width > page.width_px
            or word.top + word.height > page.height_px
            or not math.isfinite(word.confidence)
            or not 0 <= word.confidence <= 100
            for word in all_words
        )
        or min(word.confidence for word in all_words) < min_confidence
    ):
        return None

    subtotal = _money(block.values[1].text)
    vat = _money(block.values[2].text)
    printed_total = _money(block.values[3].text)
    anchored_total = _money(block.total[3].text)
    if (
        subtotal is None or vat is None or printed_total is None
        or anchored_total is None
        or candidate.subtotal_fils != subtotal
        or candidate.total_vat_fils != vat
        or candidate.grand_total_fils != printed_total
        or anchored_total != printed_total
        or min(subtotal, vat, printed_total) < 0
    ):
        return None

    rate_text = _normalize(block.values[0].text)
    if not rate_text.endswith("%") or type(block.rate_bps) is not int:
        return None
    rate_token = rate_text.removesuffix("%")
    try:
        rate = Decimal(rate_token)
    except InvalidOperation:
        return None
    rate_bps_decimal = rate * 100
    if (
        not rate.is_finite() or rate < 0 or rate > 100
        or rate_bps_decimal != rate_bps_decimal.to_integral_value()
        or int(rate_bps_decimal) != block.rate_bps
    ):
        return None
    return ReceiptTotalsRead.compare(subtotal, vat, printed_total, block.rate_bps)


def _receipt_field_observations(
    fields: tuple[FieldObservation, ...],
    pages: tuple[OCRPage, ...],
) -> tuple[FieldObservation, ...]:
    """Use the independently matched receipt summary for only its three amount fields."""
    if len(pages) != 1:
        return fields
    page = pages[0]
    block = page.receipt
    if block is None:
        return fields
    confidence_floor = min(
        word.confidence for word in (*block.header, *block.values, *block.total)
    )
    evidence = {
        "subtotal_fils": (block.values[1], min(
            confidence_floor, block.values[1].confidence,
        )),
        "total_vat_fils": (block.values[2], min(
            confidence_floor, block.values[2].confidence,
        )),
        "grand_total_fils": (block.total[3], min(
            confidence_floor, block.total[3].confidence,
        )),
    }
    replacements: dict[str, FieldObservation] = {}
    for key, (word, confidence) in evidence.items():
        replacements[key] = FieldObservation(
            field_key=key,
            status="corroborated",
            box=FieldBox(
                key,
                page.index,
                word.left / page.width_px,
                word.top / page.height_px,
                word.width / page.width_px,
                word.height / page.height_px,
                confidence / 100,
            ),
            explicit_aed=True,
            confidence_pct=confidence,
        )
    return tuple(replacements.get(item.field_key, item) for item in fields)


def _has_unresolved_extraction_warnings(
    candidate: InvoiceExtraction,
    fields: tuple[FieldObservation, ...],
) -> bool:
    invoice_number = next(
        (item for item in fields if item.field_key == "invoice_number"), None,
    )
    may_ignore_missing_number = (
        invoice_number is not None and invoice_number.status == "corroborated"
    )
    for warning in candidate.extraction_warnings:
        normalized = _normalize(warning).casefold().strip(" .!,:;")
        if not (
            may_ignore_missing_number
            and normalized in _INVOICE_NUMBER_WARNINGS
        ):
            return True
    return False


def assess_reliability(
    candidate: InvoiceExtraction,
    pages: tuple[OCRPage, ...],
    *,
    min_confidence: float,
) -> ReliabilityAssessment:
    receipt_totals = _receipt_totals(candidate, pages, min_confidence)
    fields = observe_fields(candidate, pages, min_confidence=min_confidence)
    if receipt_totals is not None:
        fields = _receipt_field_observations(fields, pages)
        table = observe_receipt_line_table(
            candidate,
            pages,
            min_confidence=min_confidence,
            rate_bps=receipt_totals.rate_bps,
            subtotal_fils=receipt_totals.subtotal_fils,
        )
    else:
        table = observe_line_table(candidate, pages, min_confidence=min_confidence)

    by_key = {item.field_key: item for item in fields}
    issues: list[ReliabilityIssue] = []
    retry_fields: set[str] = set()
    correctable = False

    def issue(key: str, reason: str) -> None:
        issues.append(ReliabilityIssue(key, reason))
        retry_fields.add(key)

    if not pages or not any(page.words or page.receipt is not None for page in pages):
        issue("line_items", "independent_ocr_unavailable")
    if candidate.currency != "AED":
        issue("currency", "unsupported_or_unknown_currency")
    else:
        for key, value in zip(
            _TOTAL_FIELDS,
            (candidate.subtotal_fils, candidate.total_vat_fils, candidate.grand_total_fils),
            strict=True,
        ):
            observed = by_key[key]
            if value is not None and value < 0:
                issue(key, "negative_amount_requires_review")
            elif observed.status != "corroborated":
                issue(key, observed.status)
                correctable |= observed.can_reread
        if receipt_totals is None and not by_key["grand_total_fils"].explicit_aed:
            issue("currency", "explicit_aed_not_corroborated")
    if table.status != "corroborated":
        issue("line_items", table.status)
        correctable |= table.can_reread
    if _has_unresolved_extraction_warnings(candidate, fields):
        issue("extraction_warnings", "unresolved_model_warning")

    # A matched amount is not a business finding. Printed arithmetic discrepancies
    # remain intact for R2; receipt summary evidence does not establish invoice READY.
    return ReliabilityAssessment(
        r2_ready=not issues,
        fields=fields,
        table=table,
        boxes=tuple(item.box for item in fields if item.box is not None),
        issues=tuple(issues),
        retry_fields=tuple(sorted(retry_fields)),
        can_reread=bool(pages) and candidate.currency == "AED" and correctable,
        receipt_totals=receipt_totals,
    )

@dataclass(frozen=True, slots=True)
class ReliableExtractionResult:
    first_extraction: ExtractionResult
    first_assessment: ReliabilityAssessment
    extraction: ExtractionResult
    assessment: ReliabilityAssessment
    ocr_error: OCRErrorCode | None
    admitted_calls: int
    reserved_output_tokens: int
    retry_outcome: RetryOutcome
    retry_error: ErrorCode | None = None


def _expired(assessment: ReliabilityAssessment) -> ReliabilityAssessment:
    return replace(
        assessment, r2_ready=False, can_reread=False,
        issues=(*assessment.issues, ReliabilityIssue("stage", "deadline_exhausted")),
    )


async def read_reliably(
    extraction: ExtractionService,
    ocr: OCRReader,
    pages: tuple[VisionPage, ...],
    *,
    limits: PageLimits,
    budget: ReliabilityBudget,
    min_confidence: float,
) -> ReliableExtractionResult:
    """At most two admissions, one OCR pass, one deadline. First failure propagates."""
    seconds = budget.timeout_seconds
    shared = extraction.shared_remaining_seconds
    if shared is not None:
        seconds = min(seconds, shared)
    if seconds <= 0:
        raise LLMError("EXECUTION_BUDGET_EXHAUSTED")
    deadline = monotonic() + seconds
    per_call = budget.max_output_tokens_per_call
    first = await read_invoice(
        extraction, ocr, pages, limits=limits,
        timeout_seconds=seconds, max_output_tokens=per_call,
        min_confidence=min_confidence,
    )
    assessment = assess_reliability(
        first.extraction.candidate, first.ocr_pages, min_confidence=min_confidence,
    )

    def initial(
        outcome: RetryOutcome, *, calls: int = 1, error: ErrorCode | None = None,
        final: ReliabilityAssessment | None = None,
    ) -> ReliableExtractionResult:
        return ReliableExtractionResult(
            first.extraction, assessment, first.extraction, final or assessment,
            first.ocr_error, calls, calls * per_call, outcome, error,
        )

    if monotonic() >= deadline:
        return initial("budget_exhausted", final=_expired(assessment))
    if assessment.r2_ready or not assessment.can_reread or first.ocr_error is not None:
        return initial("not_needed_or_unsupported")
    if 2 * per_call > budget.max_total_output_tokens:
        return initial("budget_exhausted")
    remaining = deadline - monotonic()
    if remaining <= 0:
        return initial("budget_exhausted", final=_expired(assessment))

    # Reserve the complete allowance before admitting the second request.
    # Only controlled field keys are sent; no previous model text or OCR is embedded.
    try:
        second = await extraction.extract(
            pages, timeout_seconds=remaining, max_output_tokens=per_call,
            retry_fields=assessment.retry_fields,
        )
    except LLMError as exc:
        if exc.code == "EXECUTION_BUDGET_EXHAUSTED":
            # A refusal before shared admission must not consume a second stage call.
            # A measured provider overrun does consume the admitted call.
            return initial(
                "budget_exhausted", calls=1 if exc.admitted is False else 2, error=exc.code,
            )
        return initial("failed", calls=2, error=exc.code)
    final = assess_reliability(
        second.candidate, first.ocr_pages, min_confidence=min_confidence,
    )
    if monotonic() >= deadline:
        final = _expired(final)
    return ReliableExtractionResult(
        first.extraction, assessment, second, final, first.ocr_error,
        2, 2 * per_call, "completed",
    )
