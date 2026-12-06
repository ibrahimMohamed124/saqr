"""Versioned synthetic invoice sources and deterministic demo-only adapters.

The adapters return source-reading and OCR evidence, not precomputed rule results. Demo
invoices still pass through read_reliably, rule projection, R1-R4 and normal persistence.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from app.integrations.llm_provider import LLMReply, LLMRequest, TokenUsage, VisionPage
from app.integrations.ocr_tesseract import OCRPage, OCRWord
from app.schemas.extraction import InvoiceExtraction, decode_extraction

DEMO_SEED_VERSION = "saqr-demo-2026-12-05-v1"
_MANIFEST_PATH = Path(__file__).resolve().parents[2] / "data" / "demo" / "manifest-v1.json"


@dataclass(frozen=True, slots=True)
class DemoFixture:
    fixture_id: str
    filename: str
    extraction: InvoiceExtraction
    png_bytes: bytes
    width_px: int
    height_px: int

    @property
    def content_sha256(self) -> str:
        return hashlib.sha256(self.png_bytes).hexdigest()


def _money(value_fils: int) -> str:
    return f"AED {value_fils // 100:,}.{value_fils % 100:02d}"


def _render_invoice(fixture_id: str, extraction: InvoiceExtraction) -> tuple[bytes, int, int]:
    width, height = 1400, 1800
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    draw.text((90, 70), "SAQR DEMO — TAX INVOICE", fill="#172033")
    draw.text((90, 140), f"Invoice number: {extraction.invoice_number or '—'}", fill="#172033")
    invoice_date = extraction.invoice_date.isoformat() if extraction.invoice_date else "—"
    draw.text((90, 185), f"Invoice date: {invoice_date}", fill="#172033")
    draw.text((90, 270), f"Supplier: {extraction.supplier.name or '—'}", fill="#172033")
    draw.text(
        (90, 315),
        f"Supplier TRN: {extraction.supplier.trn or 'Not provided'}",
        fill="#172033",
    )
    draw.text((90, 400), f"Buyer: {extraction.buyer.name or '—'}", fill="#172033")
    draw.text((90, 445), f"Buyer TRN: {extraction.buyer.trn or '—'}", fill="#172033")
    draw.text(
        (90, 560),
        (
            "Description       Quantity       Unit price       Taxable amount       "
            "VAT rate       VAT amount"
        ),
        fill="#172033",
    )
    if extraction.line_items:
        line = extraction.line_items[0]
        draw.text(
            (90, 620),
            f"{line.description or 'Item'}                 {line.quantity or 0}                 "
            f"{_money(line.unit_price_fils or 0)}       "
            f"{_money(line.taxable_amount_fils or 0)}       "
            f"{line.vat_rate or 0}%       {_money(line.vat_amount_fils or 0)}",
            fill="#172033",
        )
    draw.text(
        (90, 740), f"Subtotal: {_money(extraction.subtotal_fils or 0)}", fill="#172033"
    )
    draw.text(
        (90, 790), f"VAT total: {_money(extraction.total_vat_fils or 0)}", fill="#172033"
    )
    draw.text(
        (90, 840), f"Grand total: {_money(extraction.grand_total_fils or 0)}", fill="#172033"
    )
    draw.text((90, 1690), f"Synthetic fixture: {fixture_id}", fill="#667085")

    buffer = BytesIO()
    image.save(buffer, format="PNG", optimize=False)
    image.close()
    return buffer.getvalue(), width, height


@lru_cache(maxsize=1)
def get_demo_fixtures() -> tuple[DemoFixture, ...]:
    with _MANIFEST_PATH.open(encoding="utf-8") as handle:
        manifest = json.load(handle)
    if manifest.get("version") != DEMO_SEED_VERSION:
        raise ValueError("Demo manifest version does not match the processing contract")
    raw_fixtures = manifest.get("fixtures")
    if not isinstance(raw_fixtures, list) or len(raw_fixtures) != 8:
        raise ValueError("The demo manifest must contain exactly eight fixtures")

    result: list[DemoFixture] = []
    seen_ids: set[str] = set()
    for raw in raw_fixtures:
        if not isinstance(raw, dict):
            raise ValueError("Invalid demo fixture entry")
        fixture_id = raw.get("fixture_id")
        filename = raw.get("filename")
        if not isinstance(fixture_id, str) or not fixture_id or fixture_id in seen_ids:
            raise ValueError("Demo fixture IDs must be unique non-empty strings")
        if not isinstance(filename, str) or not filename.lower().endswith(".png"):
            raise ValueError("Demo fixture filename must be a PNG name")
        extraction = decode_extraction(json.dumps(raw.get("extraction"), allow_nan=False))
        png_bytes, width, height = _render_invoice(fixture_id, extraction)
        result.append(DemoFixture(fixture_id, filename, extraction, png_bytes, width, height))
        seen_ids.add(fixture_id)
    if len({item.content_sha256 for item in result}) != len(result):
        raise ValueError("Demo fixture source images must be unique")
    return tuple(result)


def _fixture_for_page(page: VisionPage) -> DemoFixture:
    digest = hashlib.sha256(page.content).hexdigest()
    for fixture in get_demo_fixtures():
        if fixture.content_sha256 == digest:
            return fixture
    raise ValueError("The page is not part of the deterministic demo manifest")


class DemoExtractionTransport:
    """Deterministic provider transport keyed by the canonical source-page bytes."""

    async def complete(self, request: LLMRequest) -> LLMReply:
        if len(request.pages) != 1:
            raise ValueError("Demo fixtures contain exactly one canonical page")
        fixture = _fixture_for_page(request.pages[0])
        return LLMReply(
            fixture.extraction.model_dump_json(),
            TokenUsage(input_tokens=100, output_tokens=350),
            actual_model="saqr-demo-fixture-v1",
        )


def _word(
    text: str,
    *,
    block: int,
    line: int,
    number: int,
    left: int,
    top: int,
    width: int | None = None,
) -> OCRWord:
    return OCRWord(
        text=text,
        block=block,
        paragraph=1,
        line=line,
        number=number,
        left=left,
        top=top,
        width=width or max(12, len(text) * 10),
        height=24,
        confidence=99.0,
    )


def _append_line(
    words: list[OCRWord],
    parts: list[str],
    *,
    block: int,
    line: int,
    top: int,
    left: int = 90,
    gap: int = 12,
) -> None:
    cursor = left
    for index, part in enumerate(parts, 1):
        width = max(12, len(part) * 10)
        words.append(
            _word(
                part,
                block=block,
                line=line,
                number=index,
                left=cursor,
                top=top,
                width=width,
            )
        )
        cursor += width + gap


def _build_demo_ocr(fixture: DemoFixture) -> OCRPage:
    extraction = fixture.extraction
    words: list[OCRWord] = []
    line = 1
    field_rows: list[tuple[str, str | None]] = [
        ("Invoice number", extraction.invoice_number),
        ("Invoice date", extraction.invoice_date.isoformat() if extraction.invoice_date else None),
        ("Supplier", extraction.supplier.name),
        ("Buyer", extraction.buyer.name),
        ("Supplier TRN", extraction.supplier.trn),
        ("Buyer TRN", extraction.buyer.trn),
        (
            "VAT total",
            _money(extraction.total_vat_fils)
            if extraction.total_vat_fils is not None
            else None,
        ),
        (
            "Grand total",
            _money(extraction.grand_total_fils)
            if extraction.grand_total_fils is not None
            else None,
        ),
    ]
    for label, value in field_rows:
        if value is None:
            continue
        _append_line(
            words,
            [*label.split(), *value.split()],
            block=1,
            line=line,
            top=100 + line * 38,
        )
        line += 1

    # The exact ten-token header and six aligned data cells are the deliberately narrow
    # table shape that A.03 accepts as independent OCR corroboration.
    header = [
        "description", "quantity", "unit", "price", "taxable",
        "amount", "vat", "rate", "vat", "amount",
    ]
    header_x = [100, 440, 560, 610, 780, 860, 1020, 1080, 1220, 1280]
    for index, (token, left) in enumerate(zip(header, header_x, strict=True), 1):
        words.append(_word(token, block=2, line=1, number=index, left=left, top=620))

    if extraction.line_items:
        item = extraction.line_items[0]
        cells = [
            item.description or "Item",
            str(item.quantity if item.quantity is not None else 0),
            _money(item.unit_price_fils or 0),
            _money(item.taxable_amount_fils or 0),
            str(item.vat_rate if item.vat_rate is not None else 0),
            _money(item.vat_amount_fils or 0),
        ]
        cell_x = [100, 440, 560, 780, 1020, 1220]
        for index, (token, left) in enumerate(zip(cells, cell_x, strict=True), 1):
            words.append(_word(token, block=2, line=2, number=index, left=left, top=680))

    if extraction.subtotal_fils is not None:
        _append_line(
            words,
            [
                "Subtotal",
                "AED",
                f"{extraction.subtotal_fils // 100:,}.{extraction.subtotal_fils % 100:02d}",
            ],
            block=2,
            line=3,
            top=740,
        )
    return OCRPage(0, fixture.width_px, fixture.height_px, tuple(words))


class DemoOCRReader:
    async def read(self, page: VisionPage, *, timeout_seconds: float) -> OCRPage:
        del timeout_seconds  # The in-process deterministic adapter performs no blocking work.
        fixture = _fixture_for_page(page)
        return _build_demo_ocr(fixture)


def demo_manifest_summary() -> dict[str, Any]:
    fixtures = get_demo_fixtures()
    return {"version": DEMO_SEED_VERSION, "fixture_ids": [item.fixture_id for item in fixtures]}
