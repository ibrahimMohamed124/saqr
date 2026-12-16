"""Local Tesseract word coordinates in the canonical image space."""

from __future__ import annotations

import asyncio
import math
import re
import subprocess
import unicodedata
from dataclasses import dataclass, field, replace
from io import BytesIO
from time import monotonic
from typing import Literal, Protocol

from PIL import Image, ImageOps

from app.integrations.llm_provider import VisionPage

OCRErrorCode = Literal["OCR_UNAVAILABLE", "OCR_TIMEOUT", "OCR_INVALID_OUTPUT"]
_HEADER = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
    "left\ttop\twidth\theight\tconf\ttext"
)

_MAX_OCR_EDGE = 3600
_MAX_OCR_UPSCALE = 3.0
_DATE_FRAGMENT = re.compile(r"^([0-9]{1,2})[/.-]([0-9]{1,2})$")
_DATE_COMPLETE = re.compile(r"^([0-9]{1,2})[/.-]([0-9]{1,2})[/.-]([0-9]{4})$")
_ISO_COMPLETE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_YEAR = re.compile(r"^[0-9]{4}$")
_DATE_LABELS = frozenset({"date", "invoice date", "تاريخ", "تاريخ الفاتورة"})
_OCR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def _prepare_ocr_image(page: VisionPage) -> tuple[VisionPage, float, float]:
    """Enhance OCR pixels without changing the canonical image or its coordinate frame."""
    try:
        with Image.open(BytesIO(page.content)) as source:
            source.load()
            oriented = ImageOps.exif_transpose(source)
            if "A" in oriented.getbands():
                rgba = oriented.convert("RGBA")
                background = Image.new("RGBA", rgba.size, "white")
                image = ImageOps.grayscale(Image.alpha_composite(background, rgba))
            else:
                image = ImageOps.grayscale(oriented)
        width, height = image.size
        scale = min(_MAX_OCR_UPSCALE, max(1.0, _MAX_OCR_EDGE / max(width, height)))
        target = (max(1, round(width * scale)), max(1, round(height * scale)))
        if target != image.size:
            image = image.resize(target, Image.Resampling.LANCZOS)
        image = ImageOps.autocontrast(image, cutoff=0.5)
        output = BytesIO()
        image.save(output, format="PNG")
    except (OSError, ValueError):
        raise OCRError("OCR_INVALID_OUTPUT") from None

    prepared = VisionPage(page.index, "image/png", output.getvalue(), *image.size)
    return prepared, image.width / width, image.height / height


def _restore_source_coordinates(
    original: VisionPage, parsed: OCRPage, scale_x: float, scale_y: float,
) -> OCRPage:
    words: list[OCRWord] = []
    for word in parsed.words:
        left = max(0, min(original.width_px - 1, math.floor(word.left / scale_x)))
        top = max(0, min(original.height_px - 1, math.floor(word.top / scale_y)))
        right = max(left + 1, min(
            original.width_px, math.ceil((word.left + word.width) / scale_x),
        ))
        bottom = max(top + 1, min(
            original.height_px, math.ceil((word.top + word.height) / scale_y),
        ))
        words.append(replace(
            word, left=left, top=top, width=right - left, height=bottom - top,
        ))
    return OCRPage(original.index, original.width_px, original.height_px, tuple(words))


class OCRError(Exception):
    def __init__(self, code: OCRErrorCode) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class OCRWord:
    text: str = field(repr=False)
    block: int
    paragraph: int
    line: int
    number: int
    left: int
    top: int
    width: int
    height: int
    confidence: float


@dataclass(frozen=True, slots=True)
class ReceiptBlock:
    header: tuple[OCRWord, ...] = field(repr=False)
    values: tuple[OCRWord, ...] = field(repr=False)
    total: tuple[OCRWord, ...] = field(repr=False)
    rate_bps: int


@dataclass(frozen=True, slots=True)
class OCRPage:
    index: int
    width_px: int
    height_px: int
    words: tuple[OCRWord, ...] = field(repr=False)
    receipt: ReceiptBlock | None = field(default=None, repr=False)


def _normalized_word(text: str) -> str:
    value = unicodedata.normalize("NFKC", text).translate(_OCR_DIGITS)
    return " ".join(value.casefold().split()).strip(" :#")


def _date_evidence_words(page: OCRPage) -> list[tuple[OCRWord, OCRWord]]:
    """Pair one printed date label with its nearby numeric date by physical geometry."""
    words = sorted(page.words, key=lambda word: (word.top, word.left))
    labels = [word for word in words if _normalized_word(word.text) in _DATE_LABELS]
    pairs: list[tuple[OCRWord, OCRWord]] = []
    for label in labels:
        candidates: list[tuple[OCRWord, OCRWord | None]] = []
        for word in words:
            if word.left <= label.left or word is label:
                continue
            vertical_overlap = min(label.top + label.height, word.top + word.height) - max(
                label.top, word.top,
            )
            if vertical_overlap <= 0:
                continue
            gap = word.left - (label.left + label.width)
            max_gap = min(page.width_px * 0.45, max(label.height, word.height) * 12)
            if gap < 0 or gap > max_gap:
                continue
            token = _normalized_word(word.text)
            if _DATE_COMPLETE.fullmatch(token) or _ISO_COMPLETE.fullmatch(token):
                candidates.append((word, None))
            elif _DATE_FRAGMENT.fullmatch(token):
                years = [
                    other for other in words
                    if other is not word and other.left > word.left
                    and _YEAR.fullmatch(_normalized_word(other.text))
                    and min(word.top + word.height, other.top + other.height)
                    > max(word.top, other.top)
                    and other.left - (word.left + word.width)
                    <= max(word.height, other.height) * 8
                ]
                for year in years:
                    candidates.append((word, year))
        for date_word, year_word in candidates:
            if year_word is None:
                value_text = _normalized_word(date_word.text)
                right = date_word.left + date_word.width
                top = date_word.top
                bottom = date_word.top + date_word.height
                confidence = min(label.confidence, date_word.confidence)
            else:
                value_text = (
                    f"{_normalized_word(date_word.text)} "
                    f"{_normalized_word(year_word.text)}"
                )
                right = year_word.left + year_word.width
                top = min(date_word.top, year_word.top)
                bottom = max(date_word.top + date_word.height, year_word.top + year_word.height)
                confidence = min(label.confidence, date_word.confidence, year_word.confidence)
            value = OCRWord(
                value_text, 1, 1, 1, 2, date_word.left, top,
                right - date_word.left, bottom - top, confidence,
            )
            pairs.append((label, value))
    return pairs


def _sparse_date_is_truncated(sparse_text: str, primary_text: str) -> bool:
    """Accept a fuller same-pixel primary reading when sparse OCR drops a month digit."""
    sparse_parts = _normalized_word(sparse_text).split()
    if len(sparse_parts) != 2:
        return False
    sparse_date = _DATE_FRAGMENT.fullmatch(sparse_parts[0])
    primary_date = _DATE_COMPLETE.fullmatch(_normalized_word(primary_text))
    if not sparse_date or not primary_date or not _YEAR.fullmatch(sparse_parts[1]):
        return False
    sparse_day, sparse_month = sparse_date.groups()
    primary_day, primary_month, primary_year = primary_date.groups()
    return (
        sparse_day == primary_day
        and sparse_parts[1] == primary_year
        and primary_month.startswith(sparse_month)
        and len(sparse_month) < len(primary_month)
    )


def _matching_primary_date(
    primary: OCRPage, label: OCRWord, sparse_value: OCRWord,
) -> OCRWord | None:
    matches: list[OCRWord] = []
    label_bottom = label.top + label.height
    label_right = label.left + label.width
    for word in primary.words:
        if not _DATE_COMPLETE.fullmatch(_normalized_word(word.text)):
            continue
        word_bottom = word.top + word.height
        if min(label_bottom, word_bottom) <= max(label.top, word.top):
            continue
        gap = word.left - label_right
        max_gap = min(primary.width_px * 0.45, max(label.height, word.height) * 12)
        if gap < 0 or gap > max_gap:
            continue
        sparse_right = sparse_value.left + sparse_value.width
        word_right = word.left + word.width
        if (
            min(sparse_right, word_right) <= max(sparse_value.left, word.left)
            or min(sparse_value.top + sparse_value.height, word_bottom)
            <= max(sparse_value.top, word.top)
        ):
            continue
        if _sparse_date_is_truncated(sparse_value.text, word.text):
            matches.append(word)
    return matches[0] if len(matches) == 1 else None


def _same_date_label_position(primary: OCRWord, sparse: OCRWord) -> bool:
    if _normalized_word(primary.text) not in _DATE_LABELS:
        return False
    if _normalized_word(primary.text) != _normalized_word(sparse.text):
        return False
    horizontal_overlap = min(
        primary.left + primary.width, sparse.left + sparse.width,
    ) - max(primary.left, sparse.left)
    vertical_overlap = min(
        primary.top + primary.height, sparse.top + sparse.height,
    ) - max(primary.top, sparse.top)
    return (
        horizontal_overlap >= 0.5 * min(primary.width, sparse.width)
        and vertical_overlap >= 0.5 * min(primary.height, sparse.height)
    )


def _append_date_evidence(primary: OCRPage, sparse: OCRPage) -> OCRPage:
    pairs = _date_evidence_words(sparse)
    if not pairs:
        return primary
    base_block = max((word.block for word in primary.words), default=0)
    added: list[OCRWord] = []
    for index, (label, value) in enumerate(pairs, start=1):
        block = base_block + index
        added.append(replace(label, block=block, paragraph=1, line=1, number=1))
        primary_date = _matching_primary_date(primary, label, value)
        selected_value = primary_date or value
        added.append(replace(selected_value, block=block, paragraph=1, line=1, number=2))
    sparse_labels = [label for label, _ in pairs]
    primary_without_recovered_date_labels = tuple(
        word for word in primary.words
        if not any(_same_date_label_position(word, label) for label in sparse_labels)
    )
    return OCRPage(
        primary.index, primary.width_px, primary.height_px,
        (*primary_without_recovered_date_labels, *added), primary.receipt,
    )


class OCRReader(Protocol):
    async def read(self, page: VisionPage, *, timeout_seconds: float) -> OCRPage:
        ...


def parse_tsv(page: VisionPage, tsv: str) -> OCRPage:
    lines = tsv.splitlines()
    if not lines or lines[0].lstrip("\ufeff") != _HEADER:
        raise OCRError("OCR_INVALID_OUTPUT")
    words: list[OCRWord] = []
    for row in lines[1:]:
        parts = row.split("\t", 11)
        if len(parts) != 12 or parts[0] != "5" or not parts[11].strip():
            continue
        try:
            page_num, block, paragraph, line, number, left, top, width, height = (
                int(part) for part in parts[1:10]
            )
            confidence = float(parts[10])
        except ValueError:
            continue
        if (
            page_num != 1 or min(block, paragraph, line, number) < 1
            or min(left, top) < 0 or min(width, height) <= 0
            or left + width > page.width_px or top + height > page.height_px
            or not math.isfinite(confidence) or not 0 <= confidence <= 100
        ):
            continue
        words.append(OCRWord(
            parts[11].strip(), block, paragraph, line, number,
            left, top, width, height, confidence,
        ))
    return OCRPage(page.index, page.width_px, page.height_px, tuple(words))


async def _run_tesseract(args: list[str], data: bytes) -> tuple[int, bytes, bytes]:
    """Run Tesseract with a thread fallback for Windows selector event loops."""
    process: asyncio.subprocess.Process | None = None
    try:
        process = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        output, diagnostics = await process.communicate(data)
        return process.returncode or 0, output, diagnostics
    except NotImplementedError:
        process = None
    finally:
        if process is not None and process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.communicate()

    def run_blocking() -> tuple[int, bytes, bytes]:
        result = subprocess.run(args, input=data, capture_output=True, check=False)  # noqa: S603
        return result.returncode, result.stdout, result.stderr

    return await asyncio.to_thread(run_blocking)


class TesseractOCR:
    def __init__(self, languages: str = "eng+ara") -> None:
        if languages not in ("eng+ara", "ara+eng", "eng", "ara"):
            raise ValueError("Unsupported OCR languages")
        self._languages = languages

    async def read(self, page: VisionPage, *, timeout_seconds: float) -> OCRPage:
        deadline = monotonic() + timeout_seconds
        primary = await self._run(page, timeout_seconds, self._languages, "3")
        if _date_evidence_words(primary):
            return primary
        remaining = deadline - monotonic()
        if remaining <= 0.01:
            return primary
        try:
            sparse = await self._run(page, remaining, self._languages, "11")
        except OCRError:
            return primary
        return _append_date_evidence(primary, sparse)

    async def read_receipt_block(self, page: VisionPage, *, timeout_seconds: float) -> OCRPage:
        return await self._run(page, timeout_seconds, "eng", "6")

    async def _run(
        self, page: VisionPage, timeout_seconds: float, languages: str, segmentation: str,
    ) -> OCRPage:
        if (
            isinstance(timeout_seconds, bool)
            or not math.isfinite(timeout_seconds) or timeout_seconds <= 0
        ):
            raise ValueError("Explicit finite OCR timeout required")
        args = [
            "tesseract", "stdin", "stdout", "-l", languages,
            "--psm", segmentation, "tsv",
        ]
        try:
            async with asyncio.timeout(timeout_seconds):
                prepared, scale_x, scale_y = await asyncio.to_thread(
                    _prepare_ocr_image, page,
                )
                returncode, output, diagnostics = await _run_tesseract(args, prepared.content)
        except TimeoutError:
            raise OCRError("OCR_TIMEOUT") from None
        except OSError:
            raise OCRError("OCR_UNAVAILABLE") from None
        if (
            returncode != 0
            or b"Failed loading language" in diagnostics
            or b"Error opening data file" in diagnostics
        ):
            raise OCRError("OCR_UNAVAILABLE")
        try:
            parsed = parse_tsv(prepared, output.decode("utf-8"))
            return _restore_source_coordinates(page, parsed, scale_x, scale_y)
        except UnicodeDecodeError:
            raise OCRError("OCR_INVALID_OUTPUT") from None
