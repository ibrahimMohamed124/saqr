"""Opt-in synthetic evaluation. Oracle, live extraction and app scoring stay distinct."""

import argparse
import asyncio
import json
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from time import monotonic
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.config import get_settings
from app.integrations.llm_provider import LLMAdapter, LLMError
from app.integrations.ocr_tesseract import OCRError, TesseractOCR
from app.integrations.openai_responses import OpenAIResponsesTransport
from app.schemas.extraction import InvoiceExtraction
from app.services.canonical_pages import PageLimits
from app.services.evaluation_dataset import (
    BY_ID,
    CASES,
    DATASET_VERSION,
    RULESET_VERSION,
    Case,
    Region,
    Rendered,
    render,
    write_fixture,
)
from app.services.extraction import ExtractionService
from app.services.extraction_reliability import (
    ReliabilityAssessment,
    ReliabilityBudget,
    assess_reliability,
    read_reliably,
)
from app.services.field_alignment import FieldBox

LIMITS = PageLimits(2, 2_000_000, 4_000_000)
BUDGET = ReliabilityBudget(45, 2048, 4096)
MODE = Literal["ocr_oracle", "live"]
# Only source facts with an unambiguous fixture oracle. Do not count warning text
# or language detection as financial accuracy. Include missing TRN as a true null.
FIELDS = (
    "invoice_number", "invoice_date", "supplier.name", "supplier.trn",
    "buyer.name", "buyer.trn", "currency", "subtotal_fils", "total_vat_fils",
    "grand_total_fils", "line_items",
)


def ratio(n: int, d: int) -> float | None:
    return round(n / d, 4) if d else None


def _field(candidate: InvoiceExtraction, key: str) -> object:
    value: object = candidate.model_dump(mode="json")
    for part in key.split("."):
        if not isinstance(value, dict):
            raise ValueError("Unexpected extraction shape")
        value = value[part]
    return value


def box_matches(expected: Region, actual: FieldBox) -> bool:
    if (
        expected.field_key != actual.field_key or expected.page != actual.page
        or actual.width <= 0 or actual.height <= 0
        or not 0 <= actual.x < actual.x + actual.width <= 1
        or not 0 <= actual.y < actual.y + actual.height <= 1
    ):
        return False
    intersection = max(0.0, min(expected.x + expected.width, actual.x + actual.width)
                       - max(expected.x, actual.x)) * max(
        0.0, min(expected.y + expected.height, actual.y + actual.height)
        - max(expected.y, actual.y),
    )
    # Allow the OCR box to include the adjacent AED marker, but not a whole row.
    return (
        intersection >= 0.5 * expected.width * expected.height
        and intersection >= 0.2 * actual.width * actual.height
    )


def score_extraction(
    case: Case, rendered: Rendered, candidate: InvoiceExtraction,
    assessment: ReliabilityAssessment, *, mode: MODE,
) -> dict[str, object]:
    expected = case.oracle()
    matches = {
        key: _field(candidate, key) == _field(expected, key)
        for key in FIELDS
    } if mode == "live" and not case.degraded else {}
    correct_boxes = 0
    emitted = 0
    for region in rendered.regions:
        boxes = [box for box in assessment.boxes if box.field_key == region.field_key]
        emitted += len(boxes)
        if len(boxes) == 1 and box_matches(region, boxes[0]):
            correct_boxes += 1
    if case.degraded:
        emitted = sum(
            box.field_key in {"subtotal_fils", "total_vat_fils", "grand_total_fils"}
            for box in assessment.boxes
        )
    gate_ok = (
        not assessment.r2_ready if case.degraded
        else assessment.r2_ready or case.review_allowed
    )
    # A supported but falsely located box is never treated as a successful review.
    geometry_ok = emitted == correct_boxes and (
        not assessment.r2_ready or correct_boxes == len(rendered.regions)
    )
    fidelity_ok = all(matches.values()) if matches and assessment.r2_ready else True
    return {
        "case": case.id, "mode": mode,
        "passed": gate_ok and geometry_ok and fidelity_ok,
        "r2_ready": assessment.r2_ready,
        "field_matches": matches,
        "fields_correct": sum(matches.values()), "fields_scored": len(matches),
        "boxes_correct": correct_boxes, "boxes_expected": len(rendered.regions),
        "boxes_emitted": emitted,
        "issues": [
            {"field": issue.field_key, "reason": issue.reason}
            for issue in assessment.issues
        ],
        "policy_version": assessment.policy_version,
    }


async def evaluate_case(
    case: Case, rendered: Rendered, extraction: ExtractionService | None,
) -> dict[str, object]:
    mode: MODE = "live" if extraction is not None else "ocr_oracle"
    start = monotonic()
    ocr = TesseractOCR("eng+ara" if case.layout == "arabic" else "eng")
    min_confidence = float(get_settings().processing_min_ocr_confidence)
    try:
        if extraction is None:
            async with asyncio.timeout(BUDGET.timeout_seconds):
                pages = tuple([await ocr.read(page, timeout_seconds=20)
                               for page in rendered.pages])
            candidate = case.oracle()
            assessment = assess_reliability(
                candidate, pages, min_confidence=min_confidence,
            )
            result = score_extraction(case, rendered, candidate, assessment, mode=mode)
            result.update({"admitted_calls": 0, "input_tokens": 0, "output_tokens": 0})
        else:
            live = await read_reliably(
                extraction, ocr, rendered.pages, limits=LIMITS, budget=BUDGET,
                min_confidence=min_confidence,
            )
            result = score_extraction(
                case, rendered, live.extraction.candidate, live.assessment, mode=mode,
            )
            usages = [live.first_extraction.metadata.usage]
            if live.admitted_calls == 2 and live.retry_outcome == "completed":
                usages.append(live.extraction.metadata.usage)
            input_counts = [usage.input_tokens for usage in usages]
            output_counts = [usage.output_tokens for usage in usages]
            result.update({
                "admitted_calls": live.admitted_calls,
                "reserved_output_tokens": live.reserved_output_tokens,
                "input_tokens": (
                    sum(x for x in input_counts if x is not None)
                    if len(usages) == live.admitted_calls and None not in input_counts else None
                ),
                "output_tokens": (
                    sum(x for x in output_counts if x is not None)
                    if len(usages) == live.admitted_calls and None not in output_counts else None
                ),
                "retry_outcome": live.retry_outcome,
                "ocr_error": live.ocr_error,
                "actual_model": live.extraction.metadata.actual_model,
            })
            if live.ocr_error is not None:
                result["passed"] = False
    except (LLMError, OCRError, TimeoutError, ValueError) as exc:
        result = {
            "case": case.id, "mode": mode, "passed": False,
            "error": (
                exc.code if isinstance(exc, (LLMError, OCRError))
                else "TIMEOUT" if isinstance(exc, TimeoutError) else "INVALID_STAGE_INPUT"
            ),
        }
    result["min_ocr_confidence"] = min_confidence
    result["elapsed_ms"] = int((monotonic() - start) * 1000)
    return result


def _sum(rows: Sequence[dict[str, object]], key: str) -> int:
    return sum(value for row in rows if isinstance(value := row.get(key), int)
               and not isinstance(value, bool))


def _complete_sum(rows: Sequence[dict[str, object]], key: str) -> int | None:
    return _sum(rows, key) if rows and all(type(row.get(key)) is int for row in rows) else None


def summarize(rows: Sequence[dict[str, object]]) -> dict[str, object]:
    measured = [row for row in rows if type(row.get("r2_ready")) is bool]
    return {
        "requested": len(rows),
        "measured": len(measured),
        "passed": sum(row.get("passed") is True for row in rows),
        "failures": sum(row.get("passed") is not True for row in rows),
        "exact_field_accuracy": ratio(_sum(rows, "fields_correct"), _sum(rows, "fields_scored")),
        "fields_scored": _sum(rows, "fields_scored"),
        "amount_box_precision": ratio(_sum(rows, "boxes_correct"), _sum(rows, "boxes_emitted")),
        "amount_box_recall": ratio(_sum(rows, "boxes_correct"), _sum(rows, "boxes_expected")),
        "r2_not_ready_rate": ratio(
            sum(row["r2_ready"] is False for row in measured), len(measured),
        ),
        "latency_ms_total": _complete_sum(rows, "elapsed_ms"),
        "input_tokens": _complete_sum(rows, "input_tokens"),
        "output_tokens": _complete_sum(rows, "output_tokens"),
        "cost_usd": None,  # No current provider pricing assumption.
        "finding_metrics": None,  # No worker/rule execution in extraction mode.
    }


class ObservedFinding(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    rule_id: str = Field(min_length=1, max_length=80)
    field_key: str = Field(min_length=1, max_length=80)


class Observation(BaseModel):
    """Sanitized synthetic app evidence only; no raw report/invoice text or IDs."""
    model_config = ConfigDict(extra="forbid", strict=True)
    case_id: str
    status: Literal["READY", "NEEDS_MANUAL_REVIEW", "FAILED"]
    findings: list[ObservedFinding] = Field(max_length=40)
    context_verified: bool = False


class AppObservations(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    dataset_version: Literal["saqr-eval-v1"]
    ruleset_version: Literal["demo-provisional-2026-12-03"]
    source: Literal["actual_app"]
    cases: list[Observation] = Field(max_length=11)


def score_app(observations: AppObservations, selected: Sequence[Case] = CASES) -> dict[str, object]:
    by_id = {row.case_id: row for row in observations.cases}
    expected_ids = {case.id for case in selected}
    if len(by_id) != len(observations.cases) or not by_id.keys() <= expected_ids:
        raise ValueError("Duplicate or unknown observation case")
    results: list[dict[str, object]] = []
    tp = fp = fn = review = failed = unscored = evaluated = 0
    negative_cases = negative_fp = 0
    for case in selected:
        observed = by_id.get(case.id)
        if observed is None or (
            (case.prior_case is not None or case.id == "TC07") and not observed.context_verified
        ):
            unscored += 1
            results.append({
                "case": case.id, "passed": False, "reason": "missing_observation_or_context",
            })
            continue
        evaluated += 1
        actual = {(finding.rule_id, finding.field_key) for finding in observed.findings}
        if len(actual) != len(observed.findings):
            raise ValueError("Duplicate observed finding")
        expected = set(case.findings)
        is_review = observed.status == "NEEDS_MANUAL_REVIEW"
        review += is_review
        failed += observed.status == "FAILED"
        if case.degraded:
            # Obscured totals cannot justify an arithmetic conclusion or READY.
            passed = is_review and not actual
            if actual:
                fp += len(actual)
            negative_cases += 1
            negative_fp += bool(actual)
        elif is_review and case.review_allowed:
            # Report abstentions separately; don't reward them as true negatives.
            unscored += 1
            passed = not actual
            fp += len(actual)
        else:
            tp += len(expected & actual) if observed.status == "READY" else 0
            fp += len(actual - expected) if observed.status == "READY" else len(actual)
            fn += len(expected - actual) if observed.status == "READY" else len(expected)
            if not expected and observed.status == "READY":
                negative_cases += 1
                negative_fp += bool(actual)
            passed = observed.status == "READY" and actual == expected
        results.append({
            "case": case.id, "passed": passed, "status": observed.status,
            "expected": sorted(expected), "observed": sorted(actual),
        })
    return {
        "mode": "reported_actual_app", "dataset_version": DATASET_VERSION,
        "ruleset_version": RULESET_VERSION,
        "provenance": "operator-supplied observations; not independently verified by this scorer",
        "results": results, "requested": len(selected),
        "passed": sum(row["passed"] is True for row in results),
        "unscored_or_abstained": unscored,
        "evaluated": evaluated,
        "manual_review_rate": ratio(review, evaluated),
        "failed_count": failed, "tp": tp, "fp": fp, "fn": fn,
        "finding_precision": ratio(tp, tp + fp), "finding_recall": ratio(tp, tp + fn),
        "false_positive_invoice_rate": ratio(negative_fp, negative_cases),
    }


def manifest(case: Case, rendered: Rendered, filename: str) -> dict[str, object]:
    return {
        "case": case.id, "file": filename, "title": case.title,
        "printed_oracle": None if case.degraded else case.oracle().model_dump(mode="json"),
        "expected_findings_if_ready": list(case.findings),
        "requires_manual_review": case.degraded, "manual_review_allowed": case.review_allowed,
        "prior_same_client_case": case.prior_case,
        "supporting_record_attached": case.supporting_record,
        "amount_regions": [asdict(region) for region in rendered.regions],
    }


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--generate-only", action="store_true")
    group.add_argument("--ocr-oracle", action="store_true")
    group.add_argument("--live", action="store_true")
    group.add_argument("--score-app", type=Path)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--arabic-font", type=Path)
    parser.add_argument("--case", choices=tuple(BY_ID), action="append")
    args = parser.parse_args()
    selected = tuple(BY_ID[key] for key in dict.fromkeys(args.case)) if args.case else CASES
    if args.score_app:
        try:
            if args.score_app.stat().st_size > 100_000:
                raise ValueError("Observation file too large")
            observations = AppObservations.model_validate_json(args.score_app.read_text())
            report = score_app(observations, selected)
        except (OSError, ValueError, ValidationError):
            parser.error("Invalid sanitized synthetic observation file")
        print(json.dumps(report, indent=2))
        return 0 if report["passed"] == len(selected) else 1
    if args.generate_only and args.output_dir is None:
        parser.error("--generate-only requires --output-dir")
    extraction = None
    if args.live:
        settings = get_settings()
        if (
            settings.llm_provider.lower() != "openai"
            or not settings.llm_model.strip() or not settings.llm_api_key.strip()
        ):
            parser.error("Live mode requires configured OpenAI model and credential")
        extraction = ExtractionService(LLMAdapter(
            "openai", settings.llm_model, OpenAIResponsesTransport(settings.llm_api_key),
        ))
    rows: list[dict[str, object]] = []
    fixtures = []
    for case in selected:
        try:
            rendered = render(case, args.arabic_font)
        except (ValueError, OSError):
            rows.append({"case": case.id, "passed": False, "error": "FIXTURE_RENDER_UNAVAILABLE"})
            continue
        if args.output_dir:
            filename = write_fixture(case, rendered, args.output_dir)
            fixtures.append(manifest(case, rendered, filename))
        if args.generate_only:
            rows.append({"case": case.id, "passed": True})
        else:
            rows.append(await evaluate_case(case, rendered, extraction))
    metadata = {"dataset_version": DATASET_VERSION, "ruleset_version": RULESET_VERSION,
                "synthetic": True}
    if args.output_dir:
        (args.output_dir / "manifest.json").write_text(
            json.dumps({**metadata, "cases": fixtures}, indent=2), encoding="utf-8",
        )
    report = {
        **metadata,
        "mode": "generate_only" if args.generate_only else "live" if args.live else "ocr_oracle",
        "results": rows,
        "summary": summarize(rows),
    }
    print(json.dumps(report, indent=2))
    return 0 if all(row.get("passed") is True for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
