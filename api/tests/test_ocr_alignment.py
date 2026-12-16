import asyncio
from datetime import date
from io import BytesIO

import pytest
from PIL import Image

from app.integrations.llm_provider import VisionPage
from app.integrations.ocr_tesseract import (
    OCRPage,
    OCRWord,
    TesseractOCR,
    _append_date_evidence,
    parse_tsv,
)
from app.schemas.extraction import InvoiceExtraction
from app.services.canonical_pages import PageLimits, validate_pages
from app.services.field_alignment import align_fields, observe_fields

HEADER = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
    "left\ttop\twidth\theight\tconf\ttext\n"
)


def image_page(index: int = 0) -> VisionPage:
    stream = BytesIO()
    Image.new("RGB", (1000, 800), "white").save(stream, format="PNG")
    return VisionPage(index, "image/png", stream.getvalue(), 1000, 800)


def tsv(rows: list[list[str]], *, confidence: int = 96) -> str:
    result = HEADER
    for line, words in enumerate(rows, 1):
        for index, text in enumerate(words, 1):
            result += (
                f"5\t1\t1\t1\t{line}\t{index}\t{index * 100}\t{line * 25}\t"
                f"85\t20\t{confidence}\t{text}\n"
            )
    return result


def candidate() -> InvoiceExtraction:
    return InvoiceExtraction(
        document_label=None,
        supplier={"name": "Example", "address": None, "trn": "012345678901234"},
        buyer={"name": None, "address": None, "trn": None},
        invoice_number="INV-01", invoice_date=None, currency="AED", line_items=[],
        subtotal_fils=125000, total_vat_fils=6250, grand_total_fils=131250,
        source_language="mixed", extraction_warnings=[],
    )


def test_canonical_content_and_limits() -> None:
    page = image_page()
    validate_pages((page,), PageLimits(2, 1000000, 100000))
    for invalid in (
        (VisionPage(0, "image/jpeg", page.content, 1000, 800),),
        (VisionPage(0, "image/png", page.content, 1000, 799),),
        (VisionPage(0, "image/png", b"bad", 1000, 800),),
        (image_page(1),),
        (page, page),
    ):
        with pytest.raises(ValueError):
            validate_pages(invalid, PageLimits(2, 1000000, 100000))
    with pytest.raises(ValueError):
        validate_pages((page,), PageLimits(2, 700000, 100000))


def test_role_anchored_arabic_and_english_boxes() -> None:
    page = image_page()
    data = tsv([
        ["Invoice", "No:", "INV-01"],
        ["Supplier", "TRN:", "٠١٢٣٤٥٦٧٨٩٠١٢٣٤"],
        ["Subtotal:", "١٬٢٥٠٫٠٠", "AED"],
        ["٦٢٫٥٠", "إجمالي", "الضريبة"],
        ["Grand", "total:", "1,312.50"],
    ])
    boxes = align_fields(candidate(), (parse_tsv(page, data),), min_confidence=80)
    by_key = {box.field_key: box for box in boxes}
    assert set(by_key) == {
        "invoice_number", "supplier.trn", "subtotal_fils",
        "total_vat_fils", "grand_total_fils",
    }
    assert by_key["invoice_number"].page == 0
    assert by_key["invoice_number"].x == pytest.approx(0.3)
    assert by_key["invoice_number"].width == pytest.approx(0.085)
    assert by_key["total_vat_fils"].x == pytest.approx(0.1)
    assert by_key["supplier.trn"].confidence == pytest.approx(0.96)


def test_no_boxes_for_ambiguous_role_wrong_amount_or_low_confidence() -> None:
    first = parse_tsv(image_page(), tsv([
        ["TRN:", "012345678901234"],
        ["Invoice", "No:", "INV-01"],
        ["Subtotal:", "1,250.001"],
        ["VAT", "total:", "62.50"],
        ["Grand", "total:", "1,312.50"],
    ]))
    second = parse_tsv(image_page(1), tsv([
        ["Invoice", "No:", "INV-01"],
        ["Grand", "total:", "1,312.50"],
    ], confidence=50))
    boxes = align_fields(candidate(), (first, second), min_confidence=80)
    assert [box.field_key for box in boxes] == ["total_vat_fils"]


def test_invalid_tsv_rows_do_not_bridge_missing_word() -> None:
    page = image_page()
    raw = tsv([["Invoice", "No:", "INV-01"]])
    raw = raw.replace("200\t25\t85", "999\t25\t85")
    parsed = parse_tsv(page, raw)
    assert len(parsed.words) == 2
    assert align_fields(candidate(), (parsed,), min_confidence=80) == ()
    assert align_fields(candidate(), (OCRPage(0, 1000, 800, ()),), min_confidence=80) == ()


def test_non_aed_money_never_aligned() -> None:
    value = candidate().model_copy(update={"currency": "other"})
    page = parse_tsv(image_page(), tsv([["VAT", "total:", "62.50"]]))
    assert align_fields(value, (page,), min_confidence=80) == ()


def test_observations_retain_only_the_unique_line_score_without_raw_ocr_text() -> None:
    invoice = candidate()
    observed = observe_fields(
        invoice,
        (
            parse_tsv(
                image_page(),
                tsv([
                    ["Invoice", "No:", "INV-01"],
                    ["VAT", "total:", "60.00"],
                    ["Grand", "total:", "1,312.50"],
                ]),
            ),
        ),
        min_confidence=80,
    )
    by_key = {item.field_key: item for item in observed}

    assert by_key["invoice_number"].status == "corroborated"
    assert by_key["invoice_number"].confidence_pct == 96
    assert by_key["invoice_number"].box is not None
    assert by_key["invoice_number"].box.confidence == pytest.approx(0.96)

    assert by_key["total_vat_fils"].status == "conflict"
    assert by_key["total_vat_fils"].confidence_pct == 96
    assert by_key["total_vat_fils"].box is None

    assert by_key["grand_total_fils"].status == "corroborated"
    assert by_key["grand_total_fils"].confidence_pct == 96


def test_low_confidence_and_ambiguous_fields_keep_no_geometry() -> None:
    low = parse_tsv(
        image_page(),
        tsv([["Invoice", "No:", "INV-01"]], confidence=50),
    )
    ambiguous = parse_tsv(
        image_page(),
        tsv([
            ["Invoice", "No:", "INV-01"],
            ["Invoice", "number:", "INV-01"],
        ]),
    )

    low_result = {
        item.field_key: item for item in observe_fields(
            candidate(), (low,), min_confidence=80,
        )
    }["invoice_number"]
    ambiguous_result = {
        item.field_key: item for item in observe_fields(
            candidate(), (ambiguous,), min_confidence=80,
        )
    }["invoice_number"]

    assert low_result.status == "low_confidence"
    assert low_result.confidence_pct == 50
    assert low_result.box is None
    assert ambiguous_result.status == "ambiguous"
    assert ambiguous_result.confidence_pct is None
    assert ambiguous_result.box is None


def test_uae_receipt_date_with_timestamp_is_corroborated_from_sparse_ocr() -> None:
    invoice = candidate().model_copy(update={"invoice_date": date(2026, 12, 8)})
    page = parse_tsv(image_page(), tsv([["Date", "08/12", "2026", "01:13:13"]]))

    observed = {
        item.field_key: item for item in observe_fields(
            invoice, (page,), min_confidence=80,
        )
    }["invoice_date"]

    assert observed.status == "corroborated"
    assert observed.box is not None


def test_numeric_date_without_explicit_uae_context_is_not_interpreted_day_first() -> None:
    invoice = candidate().model_copy(update={
        "invoice_date": date(2026, 12, 8),
        "currency": None,
        "supplier": candidate().supplier.model_copy(update={"trn": None}),
    })
    page = parse_tsv(image_page(), tsv([["Date", "08/12/2026", "01:13:13"]]))

    observed = {
        item.field_key: item for item in observe_fields(
            invoice, (page,), min_confidence=80,
        )
    }["invoice_date"]

    assert observed.status == "conflict"
    assert observed.box is None


def test_sparse_date_pass_is_used_only_when_primary_ocr_misses_date(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    primary = OCRPage(0, 1000, 800, tuple())
    sparse = OCRPage(0, 1000, 800, (
        OCRWord("Date", 1, 1, 1, 1, 100, 200, 42, 20, 96),
        OCRWord("08/12", 2, 1, 1, 1, 300, 202, 50, 18, 97),
        OCRWord("2026", 2, 1, 1, 2, 360, 202, 44, 18, 97),
        OCRWord("01:13:13", 2, 1, 1, 3, 414, 202, 66, 18, 95),
    ))
    calls: list[str] = []

    async def fake_run(
        self: TesseractOCR, page: VisionPage, timeout_seconds: float,
        languages: str, segmentation: str,
    ) -> OCRPage:
        del self, page, timeout_seconds, languages
        calls.append(segmentation)
        return primary if segmentation == "3" else sparse

    monkeypatch.setattr(TesseractOCR, "_run", fake_run)
    result = asyncio.run(TesseractOCR("eng").read(image_page(), timeout_seconds=2))

    assert calls == ["3", "11"]
    invoice = candidate().model_copy(update={"invoice_date": date(2026, 12, 8)})
    observed = {
        item.field_key: item for item in observe_fields(
            invoice, (result,), min_confidence=80,
        )
    }["invoice_date"]
    assert observed.status == "corroborated"
    assert observed.box is not None


def test_sparse_date_digit_drop_uses_unique_full_primary_reading() -> None:
    invoice = candidate().model_copy(update={"invoice_date": date(2026, 12, 8)})
    primary = OCRPage(0, 720, 1280, (
        OCRWord("08/12/2026", 7, 1, 1, 1, 375, 413, 85, 29, 92.1),
    ))
    sparse = OCRPage(0, 720, 1280, (
        OCRWord("Date", 18, 1, 1, 1, 176, 414, 34, 29, 84.1),
        OCRWord("08/1", 19, 1, 1, 1, 375, 428, 31, 14, 94.9),
        OCRWord("2026", 22, 1, 1, 1, 426, 426, 34, 15, 96.3),
    ))

    combined = _append_date_evidence(primary, sparse)
    observed = {
        item.field_key: item for item in observe_fields(
            invoice, (combined,), min_confidence=80,
        )
    }["invoice_date"]

    assert observed.status == "corroborated"
    assert observed.box is not None
    assert observed.box.confidence == pytest.approx(0.841)


def test_sparse_date_digit_drop_does_not_override_a_different_primary_date() -> None:
    invoice = candidate().model_copy(update={"invoice_date": date(2026, 12, 8)})
    primary = OCRPage(0, 720, 1280, (
        OCRWord("08/2/2026", 7, 1, 1, 1, 375, 413, 85, 29, 92.1),
    ))
    sparse = OCRPage(0, 720, 1280, (
        OCRWord("Date", 18, 1, 1, 1, 176, 414, 34, 29, 84.1),
        OCRWord("08/1", 19, 1, 1, 1, 375, 428, 31, 14, 94.9),
        OCRWord("2026", 22, 1, 1, 1, 426, 426, 34, 15, 96.3),
    ))

    combined = _append_date_evidence(primary, sparse)
    observed = {
        item.field_key: item for item in observe_fields(
            invoice, (combined,), min_confidence=80,
        )
    }["invoice_date"]

    assert observed.status == "conflict"
    assert observed.box is None


def test_sparse_date_merge_preserves_an_unmatched_primary_date_label() -> None:
    invoice = candidate().model_copy(update={"invoice_date": date(2026, 12, 8)})
    primary = OCRPage(0, 720, 1280, (
        OCRWord("Invoice", 3, 1, 1, 1, 50, 200, 42, 29, 82.0),
        OCRWord("Date", 3, 1, 1, 2, 100, 200, 34, 29, 82.0),
        OCRWord("08/12/2026", 7, 1, 1, 1, 375, 413, 85, 29, 92.1),
    ))
    sparse = OCRPage(0, 720, 1280, (
        OCRWord("Date", 18, 1, 1, 1, 176, 414, 34, 29, 84.1),
        OCRWord("08/1", 19, 1, 1, 1, 375, 428, 31, 14, 94.9),
        OCRWord("2026", 22, 1, 1, 1, 426, 426, 34, 15, 96.3),
    ))

    combined = _append_date_evidence(primary, sparse)
    observed = {
        item.field_key: item for item in observe_fields(
            invoice, (combined,), min_confidence=80,
        )
    }["invoice_date"]

    assert observed.status == "ambiguous"
    assert observed.box is None


def test_sparse_date_pass_does_not_replace_primary_ocr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    primary = parse_tsv(image_page(), tsv([["Date", "2026-12-08"]]))
    calls: list[str] = []

    async def fake_run(
        self: TesseractOCR, page: VisionPage, timeout_seconds: float,
        languages: str, segmentation: str,
    ) -> OCRPage:
        del self, page, timeout_seconds, languages
        calls.append(segmentation)
        return primary

    monkeypatch.setattr(TesseractOCR, "_run", fake_run)
    result = asyncio.run(TesseractOCR("eng").read(image_page(), timeout_seconds=2))

    assert calls == ["3"]
    assert result == primary


def test_tesseract_ocr_enhances_small_images_and_restores_canonical_coordinates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    async def fake_tesseract(
        args: list[str], data: bytes,
    ) -> tuple[int, bytes, bytes]:
        with Image.open(BytesIO(data)) as enhanced:
            assert enhanced.mode == "L"
            assert enhanced.size == (3000, 2400)
        tsv = HEADER + "\t".join((
            "5", "1", "1", "1", "1", "1", "60", "120", "30", "24", "96", "Date",
        )) + "\n"
        return 0, tsv.encode("utf-8"), b""

    small = BytesIO()
    Image.new("RGB", (1000, 800), (230, 225, 215)).save(small, format="PNG")
    source = VisionPage(0, "image/png", small.getvalue(), 1000, 800)
    monkeypatch.setattr("app.integrations.ocr_tesseract._run_tesseract", fake_tesseract)

    result = asyncio.run(TesseractOCR("eng").read(source, timeout_seconds=2))

    assert result.width_px == 1000
    assert result.height_px == 800
    assert len(result.words) == 1
    word = result.words[0]
    assert (word.left, word.top, word.width, word.height) == (20, 40, 10, 8)
