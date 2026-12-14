from __future__ import annotations

import asyncio

from io import BytesIO

import pytest
from PIL import Image

from app.integrations.llm_provider import VisionPage
from app.integrations.ocr_tesseract import OCRPage, OCRWord
from app.services.receipt_ocr import _match, refine_receipt


def _row(
    tokens: tuple[str, ...],
    *,
    line: int,
    top: int,
    positions: tuple[int, ...],
    height: int = 12,
) -> list[OCRWord]:
    return [
        OCRWord(token, 1, 1, line, index, left, top, 30, height, 96)
        for index, (token, left) in enumerate(zip(tokens, positions, strict=True), 1)
    ]


def _receipt_rows(total_top: int) -> tuple[
    list[OCRWord], list[OCRWord], OCRPage, OCRPage, tuple[int, int, int, int],
]:
    header = _row(
        ("VAT", "Rate", "W/O", "VAT", "VAT", "Val.", "With", "VAT"),
        line=1, top=250, positions=(20, 60, 140, 180, 260, 300, 380, 420),
    )
    values = _row(
        ("5.00%", "126.67", "6.33", "133.00"),
        line=2, top=275, positions=(45, 165, 285, 405),
    )
    total = _row(
        ("TOTAL", "IN", "AED", "133.00"),
        line=3, top=total_top, positions=(20, 65, 110, 155),
    )
    source_page = OCRPage(0, 1000, 800, tuple(values + total))

    rect = (0, 200, 500, 500)

    def to_crop(word: OCRWord) -> OCRWord:
        return OCRWord(
            word.text,
            word.block,
            word.paragraph,
            word.line,
            word.number,
            round(word.left * 1.5),
            round((word.top - rect[1]) * 1.5),
            round(word.width * 1.5),
            round(word.height * 1.5),
            word.confidence,
        )

    crop_words = tuple(
        to_crop(word) for word in (*header, *values)
    )
    crop_page = OCRPage(0, 750, 450, crop_words)
    return header, values, source_page, crop_page, rect


@pytest.mark.parametrize("total_top", [210, 350])
def test_receipt_total_anchor_can_appear_above_or_below_vat_summary(
    total_top: int,
) -> None:
    header, values, source_page, crop_page, rect = _receipt_rows(total_top)

    result = _match(
        header,
        values,
        source_page,
        crop_page,
        rect,
        header_height=12,
        min_confidence=80,
    )

    assert result is not None
    assert tuple(word.text for word in result.total) == ("TOTAL", "IN", "AED", "133.00")
    assert tuple(word.text for word in result.header) == (
        "VAT", "Rate", "W/O", "VAT", "VAT", "Val.", "With", "VAT",
    )
    assert tuple(word.text for word in result.values) == (
        "5.00%", "126.67", "6.33", "133.00",
    )


def test_receipt_total_anchor_overlapping_vat_summary_is_rejected() -> None:
    header, values, source_page, crop_page, rect = _receipt_rows(total_top=258)

    result = _match(
        header,
        values,
        source_page,
        crop_page,
        rect,
        header_height=12,
        min_confidence=80,
    )

    assert result is None



def test_refine_receipt_builds_evidence_when_total_is_below_summary() -> None:
    header, values, source_page, crop_page, _rect = _receipt_rows(total_top=350)
    total = list(source_page.words[len(values):])
    source_ocr = OCRPage(0, 1000, 800, tuple(values + total))

    rect = (2, 190, 474, 299)

    def to_crop(word: OCRWord) -> OCRWord:
        return OCRWord(
            word.text,
            word.block,
            word.paragraph,
            word.line,
            word.number,
            round((word.left - rect[0]) * 1.5),
            round((word.top - rect[1]) * 1.5),
            round(word.width * 1.5),
            round(word.height * 1.5),
            word.confidence,
        )

    crop_ocr = OCRPage(
        0,
        708,
        164,
        tuple(to_crop(word) for word in (*header, *values)),
    )

    class Reader:
        calls = 0

        async def read_receipt_block(
            self, page: VisionPage, *, timeout_seconds: float,
        ) -> OCRPage:
            self.calls += 1
            assert timeout_seconds > 0
            if self.calls == 1:
                assert (page.width_px, page.height_px) == (1000, 800)
                return source_ocr
            assert (page.width_px, page.height_px) == (708, 164)
            return crop_ocr

    image = BytesIO()
    Image.new("RGB", (1000, 800), "white").save(image, format="PNG")
    source = VisionPage(0, "image/png", image.getvalue(), 1000, 800)
    first_pass = OCRPage(0, 1000, 800, tuple(header + values))
    reader = Reader()

    result = asyncio.run(refine_receipt(
        source, first_pass, reader, timeout_seconds=2, min_confidence=80,
    ))

    assert reader.calls == 2
    assert result.receipt is not None
    assert tuple(word.text for word in result.receipt.total) == (
        "TOTAL", "IN", "AED", "133.00",
    )
