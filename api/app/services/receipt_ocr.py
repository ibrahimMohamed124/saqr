"""Bounded, local reread of a single-rate thermal receipt VAT summary."""

import asyncio
import re
from dataclasses import replace
from decimal import Decimal
from io import BytesIO
from time import monotonic

from PIL import Image

from app.integrations.llm_provider import VisionPage
from app.integrations.ocr_tesseract import OCRError, OCRPage, OCRWord, ReceiptBlock, TesseractOCR
from app.services.field_alignment import _left_to_right, _lines, _normalize

_HEADER = "vat rate w/o vat vat val with vat"
_AMOUNT = re.compile(r"(?:\d{1,3}(?:,\d{3})+|\d{1,12})\.\d{2}", re.ASCII)
_RATE = re.compile(r"\d{1,2}(?:\.\d{1,2})?%", re.ASCII)
_MONEY = re.compile(r"(?:\d{1,3}(?:,\d{3})+|\d{1,12})(?:\.\d{1,2})?", re.ASCII)


def _tokens(row: list[OCRWord]) -> list[str]:
    return [_normalize(word.text).casefold() for word in row]


def _header(row: list[OCRWord]) -> bool:
    return len(row) == 8 and " ".join(_tokens(row)).replace("val.", "val") == _HEADER


def _header_candidate(row: list[OCRWord]) -> bool:
    """Locate a likely thermal header; it is not evidence until the crop reread."""
    tokens = _tokens(row)
    return (
        len(row) == 8 and tokens[0:2] == ["vat", "rate"]
        and tokens[3:5] == ["vat", "vat"] and tokens[7] == "vat"
    )


def _values(row: list[OCRWord]) -> bool:
    tokens = _tokens(row)
    return (
        len(tokens) == 4 and bool(_RATE.fullmatch(tokens[0]))
        and all(_AMOUNT.fullmatch(token) for token in tokens[1:])
    )


def _money_fils(token: str) -> int | None:
    normalized = _normalize(token)
    if not _MONEY.fullmatch(normalized):
        return None
    value = Decimal(normalized.replace(",", "")) * 100
    return int(value) if value == value.to_integral_value() else None


def _crop(page: VisionPage, rect: tuple[int, int, int, int]) -> VisionPage:
    with Image.open(BytesIO(page.content)) as image:
        strip = image.crop(rect).convert("L")
    # Thermal print is faint and condensed. Binarize and enlarge only the crop;
    # the source image stays unchanged and the transform is reversed below.
    strip = strip.resize(
        (round(strip.width * 1.5), round(strip.height * 1.5)), Image.Resampling.LANCZOS,
    ).point(lambda pixel: 255 if pixel > 150 else 0)
    output = BytesIO()
    strip.save(output, format="PNG")
    return VisionPage(page.index, "image/png", output.getvalue(), *strip.size)


def _total_matches(row: list[OCRWord], expected_gross: str) -> list[list[OCRWord]]:
    tokens = _tokens(row)
    matches: list[list[OCRWord]] = []
    for start in range(len(row) - 3):
        if (
            tokens[start:start + 3] == ["total", "in", "aed"]
            and _money_fils(tokens[start + 3]) is not None
        ):
            matches.append(row[start:start + 4])
    expected_fils = _money_fils(expected_gross)
    return [
        match for match in matches
        if expected_fils is not None and _money_fils(_tokens(match)[-1]) == expected_fils
    ]


def _map_to_page(
    word: OCRWord, rect: tuple[int, int, int, int], reread_width: int, reread_height: int,
) -> OCRWord:
    left, top, right, _ = rect
    bottom = rect[3]
    scale_x = (right - left) / reread_width
    scale_y = (bottom - top) / reread_height
    x = round(word.left * scale_x)
    y = round(word.top * scale_y)
    return replace(
        word,
        left=left + x,
        top=top + y,
        width=round((word.left + word.width) * scale_x) - x,
        height=round((word.top + word.height) * scale_y) - y,
    )


def _match(
    header: list[OCRWord], values: list[OCRWord], source_reread: OCRPage,
    crop_reread: OCRPage, rect: tuple[int, int, int, int], header_height: int,
    min_confidence: float,
) -> ReceiptBlock | None:
    source_rows = _lines(source_reread)
    source_values = [row for row in source_rows if _values(row)]
    if len(source_values) != 1 or _tokens(source_values[0]) != _tokens(values):
        return None
    source_value = source_values[0]
    total_matches = [
        match for row in source_rows for match in _total_matches(row, _tokens(values)[-1])
    ]
    total_anchors = [
        (row, start) for row in source_rows
        for start in range(len(row) - 2)
        if _tokens(row)[start:start + 3] == ["total", "in", "aed"]
    ]
    if len(total_matches) != 1 or len(total_anchors) != 1:
        return None
    total = total_matches[0]
    if min(word.confidence for word in source_value + total) < min_confidence:
        return None

    rows = sorted(_lines(crop_reread), key=lambda row: min(word.top for word in row))
    headers = [row for row in rows if _header(row)]
    if len(headers) != 1:
        return None
    labels = headers[0]

    original_values = _tokens(values)
    reread_value_rows: list[list[OCRWord]] = []
    for row in rows:
        if (
            len(row) == 4
            and _normalize(row[0].text).removesuffix("%") == original_values[0].removesuffix("%")
            and _tokens(row)[1:] == original_values[1:]
        ):
            reread_value_rows.append(row)
    if len(reread_value_rows) != 1:
        return None
    amounts = reread_value_rows[0]

    mapped_header = [
        _map_to_page(word, rect, crop_reread.width_px, crop_reread.height_px)
        for word in labels
    ]
    mapped_values = [
        _map_to_page(word, rect, crop_reread.width_px, crop_reread.height_px)
        for word in amounts
    ]
    original = header + values
    observed = mapped_header + mapped_values
    if len(original) != len(observed):
        return None
    merged: list[OCRWord] = []
    for index, (old, new) in enumerate(zip(original, observed, strict=True)):
        overlaps = (
            new.left < old.left + old.width and old.left < new.left + new.width
            and abs(old.top + old.height / 2 - new.top - new.height / 2) <= header_height
        )
        if not overlaps:
            return None
        confidence = max(old.confidence, new.confidence)
        if index >= len(header):
            confidence = max(confidence, source_value[index - len(header)].confidence)
        merged.append(replace(old, confidence=confidence))
    summary_top = min(word.top for word in mapped_header + mapped_values)
    summary_bottom = max(
        word.top + word.height for word in mapped_header + mapped_values
    )
    total_top = min(word.top for word in total)
    total_bottom = max(word.top + word.height for word in total)
    overlaps_summary = total_top < summary_bottom and total_bottom > summary_top
    if (
        not all(_left_to_right(row) for row in (labels, amounts, total))
        or overlaps_summary
    ):
        return None
    rate = int(Decimal(original_values[0].removesuffix("%")) * 100)
    return ReceiptBlock(
        tuple(merged[:8]), tuple(merged[8:]), tuple(total), rate,
    )


async def refine_receipt(
    source: VisionPage, page: OCRPage, reader: TesseractOCR, *, timeout_seconds: float,
    min_confidence: float = 75,
) -> OCRPage:
    """Use a likely header only to locate a crop; the crop must confirm every label/value."""
    deadline = monotonic() + min(timeout_seconds, 3.0)
    rows = _lines(page)
    headers = [row for row in rows if _header_candidate(row)]
    values = [row for row in rows if _values(row)]
    if len(headers) != 1 or len(values) != 1:
        return page
    header, value_row = headers[0], values[0]
    if not _left_to_right(header) or not _left_to_right(value_row):
        return page

    header_top = min(word.top for word in header)
    header_bottom = max(word.top + word.height for word in header)
    header_height = header_bottom - header_top
    value_top = min(word.top for word in value_row)
    value_bottom = max(word.top + word.height for word in value_row)
    if (
        header_height < 6
        or value_top + min(word.height for word in value_row) / 2
        <= header_top + header_height / 2
        or value_top - header_bottom < -header_height / 2
        or value_top - header_bottom > 3 * header_height
    ):
        return page
    for index, value in enumerate(value_row):
        center = value.left + value.width / 2
        first, last = header[index * 2:index * 2 + 2]
        if not first.left <= center <= last.left + last.width:
            return page

    left = max(0, min(header[0].left, value_row[0].left) - round(1.5 * header_height))
    right = min(
        page.width_px,
        max(word.left + word.width for word in header + value_row) + 2 * header_height,
    )
    rect = (
        left, max(0, header_top - 5 * header_height), right,
        min(page.height_px, value_bottom + header_height),
    )
    if (right - left) * (rect[3] - rect[1]) > 1_000_000:
        return page
    try:
        source_remaining = deadline - monotonic()
        if source_remaining <= 0:
            return page
        source_reread = await reader.read_receipt_block(
            source, timeout_seconds=source_remaining,
        )
        block = await asyncio.to_thread(_crop, source, rect)
        remaining = deadline - monotonic()
        if remaining <= 0:
            return page
        crop_reread = await reader.read_receipt_block(block, timeout_seconds=remaining)
    except (OCRError, OSError, ValueError):
        return page
    receipt = _match(
        header, value_row, source_reread, crop_reread, rect, header_height,
        min_confidence,
    )
    return replace(page, receipt=receipt) if receipt is not None else page
