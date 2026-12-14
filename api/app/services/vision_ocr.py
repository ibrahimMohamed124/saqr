"""Read one invoice, retaining independent OCR geometry and unverified candidate."""

import asyncio
import math
from dataclasses import dataclass, field
from time import monotonic

from app.integrations.llm_provider import LLMError, VisionPage
from app.integrations.ocr_tesseract import (
    OCRError,
    OCRErrorCode,
    OCRPage,
    OCRReader,
    TesseractOCR,
)
from app.services.canonical_pages import PageLimits, validate_pages
from app.services.extraction import ExtractionResult, ExtractionService
from app.services.field_alignment import FieldBox, align_fields
from app.services.receipt_ocr import refine_receipt


@dataclass(frozen=True, slots=True)
class VisionOCRResult:
    extraction: ExtractionResult
    boxes: tuple[FieldBox, ...]
    ocr_error: OCRErrorCode | None
    ocr_pages: tuple[OCRPage, ...] = field(default=(), repr=False)


async def read_invoice(
    extraction: ExtractionService,
    ocr: OCRReader,
    pages: tuple[VisionPage, ...],
    *,
    limits: PageLimits,
    timeout_seconds: float,
    max_output_tokens: int,
    min_confidence: float,
) -> VisionOCRResult:
    if (
        isinstance(timeout_seconds, bool) or not math.isfinite(timeout_seconds)
        or timeout_seconds <= 0
        or type(max_output_tokens) is not int or max_output_tokens <= 0
        or isinstance(min_confidence, bool) or not math.isfinite(min_confidence)
        or not 0 < min_confidence <= 100
    ):
        raise ValueError("Explicit positive finite stage limits required")
    deadline = monotonic() + timeout_seconds
    validate_pages(pages, limits)

    def remaining() -> float:
        return deadline - monotonic()

    if remaining() <= 0:
        raise LLMError("PROVIDER_TIMEOUT")

    async def collect_ocr() -> tuple[tuple[OCRPage, ...], OCRErrorCode | None]:
        result: list[OCRPage] = []
        try:
            for page in pages:
                budget = remaining()
                if budget <= 0:
                    raise OCRError("OCR_TIMEOUT")
                async with asyncio.timeout(budget):
                    observed = await ocr.read(page, timeout_seconds=budget)
                if (
                    observed.index != page.index
                    or observed.width_px != page.width_px
                    or observed.height_px != page.height_px
                ):
                    raise OCRError("OCR_INVALID_OUTPUT")
                if len(pages) == 1 and isinstance(ocr, TesseractOCR) and remaining() > 0.5:
                    observed = await refine_receipt(
                        page, observed, ocr, timeout_seconds=remaining() - 0.25,
                        min_confidence=min_confidence,
                    )
                result.append(observed)
        except OCRError as exc:
            return (), exc.code
        except TimeoutError:
            return (), "OCR_TIMEOUT"
        return tuple(result), None

    # Both receive the same deadline; cancellation never triggers a second model call.
    task = asyncio.create_task(collect_ocr())
    try:
        extracted = await extraction.extract(
            pages, timeout_seconds=max(remaining(), 1e-9),
            max_output_tokens=max_output_tokens,
        )
        ocr_pages, error = await task
        if error is not None:
            return VisionOCRResult(extracted, (), error)
        if remaining() <= 0:
            return VisionOCRResult(extracted, (), "OCR_TIMEOUT")
        boxes = align_fields(extracted.candidate, ocr_pages, min_confidence=min_confidence)
        if remaining() <= 0:
            return VisionOCRResult(extracted, (), "OCR_TIMEOUT")
        return VisionOCRResult(extracted, boxes, None, ocr_pages)
    finally:
        if not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
