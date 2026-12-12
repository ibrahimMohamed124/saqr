"""Fixed, synthetic evaluation cases; expectations are NOT legal determinations."""

from dataclasses import dataclass
from datetime import date
from io import BytesIO
from pathlib import Path
from typing import Literal

from PIL import Image, ImageDraw, ImageFilter, ImageFont, features

from app.integrations.llm_provider import VisionPage
from app.schemas.extraction import InvoiceExtraction, InvoiceLine, InvoiceParty

DATASET_VERSION: Literal["saqr-eval-v1"] = "saqr-eval-v1"
RULESET_VERSION: Literal["demo-provisional-2026-12-03"] = "demo-provisional-2026-12-03"
FindingKey = tuple[str, str]
R2 = "R2_VAT_ARITHMETIC"
SIZE = (1500, 1040)
FONT_SIZE = 38
TOTAL_ROWS = (
    ("subtotal_fils", 790), ("total_vat_fils", 840), ("grand_total_fils", 890),
)


@dataclass(frozen=True, slots=True)
class Case:
    id: str
    title: str
    number: str
    subtotal: int = 15000
    vat: int = 750
    total: int = 15750
    unit: int = 7500
    supplier_trn: str | None = "100000000000003"
    findings: tuple[FindingKey, ...] = ()
    review_allowed: bool = False
    degraded: bool = False
    layout: str = "standard"
    prior_case: str | None = None
    supporting_record: bool = False

    def oracle(self) -> InvoiceExtraction:
        return InvoiceExtraction(
            document_label="SYNTHETIC TEST INVOICE",
            supplier=InvoiceParty(
                name="Example Office Trading", address=None, trn=self.supplier_trn,
            ),
            buyer=InvoiceParty(
                name="Example Customer", address=None, trn="100000000000004",
            ),
            invoice_number=self.number,
            invoice_date=date(2026, 12, 1),
            currency="AED",
            line_items=[InvoiceLine(
                description="Supplies", quantity=2.0, unit_price_fils=self.unit,
                taxable_amount_fils=self.unit * 2, vat_rate=5.0,
                vat_amount_fils=self.unit // 10,
            )],
            subtotal_fils=self.subtotal, total_vat_fils=self.vat,
            grand_total_fils=self.total,
            source_language="mixed" if self.layout == "arabic" else "en",
            extraction_warnings=[],
        )


CASES = (
    Case("TC01", "Complete correct invoice", "EVAL-001"),
    Case("TC02", "Printed VAT mismatch", "EVAL-002", vat=700,
         findings=((R2, "totals.total_vat_fils"),)),
    Case("TC03", "Printed subtotal mismatch", "EVAL-003", subtotal=14900,
         findings=((R2, "totals.subtotal_fils"),)),
    Case("TC04", "Printed grand total mismatch", "EVAL-004", total=15700,
         findings=((R2, "totals.grand_total_fils"),)),
    Case("TC05", "Missing supplier TRN", "EVAL-005", supplier_trn=None,
         findings=(("R1_REQUIRED_DETAILS", "supplier.trn"),)),
    Case("TC06", "Possible duplicate", "EVAL-001", prior_case="TC01",
         findings=(("R4_POSSIBLE_DUPLICATE", "invoice_number"),)),
    Case("TC07", "Large purchase without record", "EVAL-007",
         unit=500000, subtotal=1000000, vat=50000, total=1050000,
         findings=(("R3_CHECK_RECORD", "check_record"),)),
    Case("TC08", "Obscured and blurred source", "EVAL-008",
         degraded=True, review_allowed=True),
    Case("TC09", "Alternative amount labels", "EVAL-009",
         layout="alternative", review_allowed=True),
    Case("TC10", "Bilingual Arabic-English", "EVAL-010",
         layout="arabic", review_allowed=True),
    Case("TC11", "Two-page PDF", "EVAL-011",
         layout="multipage", review_allowed=True),
)
BY_ID = {case.id: case for case in CASES}


def amount(fils: int) -> str:
    return f"{fils // 100}.{fils % 100:02d}"


@dataclass(frozen=True, slots=True)
class Region:
    field_key: str
    page: int
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True, slots=True)
class Rendered:
    pages: tuple[VisionPage, ...]
    regions: tuple[Region, ...]


def render(case: Case, arabic_font: Path | None = None) -> Rendered:
    """Only built-in cases; normalized regions derive from drawn source glyph bounds."""
    if BY_ID.get(case.id) != case:
        raise ValueError("Only fixed synthetic cases are supported")
    font = ImageFont.load_default(size=FONT_SIZE)
    rtl_font = None
    if case.layout == "arabic":
        if arabic_font is None or not features.check("raqm"):
            raise ValueError("Arabic case requires --arabic-font and Pillow RAQM")
        rtl_font = ImageFont.truetype(
            str(arabic_font), FONT_SIZE, layout_engine=ImageFont.Layout.RAQM,
        )
    count = 2 if case.layout == "multipage" else 1
    images = [Image.new("RGB", SIZE, "white") for _ in range(count)]
    regions: list[Region] = []

    def line(page: int, y: int, text: str) -> None:
        ImageDraw.Draw(images[page]).text((48, y), text, font=font, fill="black")

    line(0, 35, "SYNTHETIC TEST INVOICE")
    line(0, 95, f"Invoice No: {case.number}")
    line(0, 150, "Invoice Date: 2026-12-01")
    line(0, 205, "Supplier: Example Office Trading")
    if case.supplier_trn:
        line(0, 260, f"Supplier TRN: {case.supplier_trn}")
    line(0, 315, "Buyer: Example Customer")
    line(0, 370, "Buyer TRN: 100000000000004")
    if rtl_font is not None:
        ImageDraw.Draw(images[0]).text(
            (1400, 45), "فاتورة اختبار اصطناعية", font=rtl_font,
            anchor="ra", direction="rtl", fill="black",
        )
        ImageDraw.Draw(images[0]).text(
            (1400, 440), "المبالغ بالدرهم الإماراتي", font=rtl_font,
            anchor="ra", direction="rtl", fill="black",
        )
    page = count - 1
    if count == 2:
        line(0, 490, "Line items and totals on page 2")
        line(1, 35, "SYNTHETIC TEST INVOICE - continued")
    draw = ImageDraw.Draw(images[page])
    headers = ("Description", "Quantity", "Unit price", "Taxable amount", "VAT rate", "VAT amount")
    line(page, 690, " ".join(headers))
    values = (
        "Supplies", "2", amount(case.unit), amount(case.unit * 2),
        "5%", amount(case.unit // 10),
    )
    for i, (header, value) in enumerate(zip(headers, values, strict=True)):
        prefix = " ".join(headers[:i]) + (" " if i else "")
        center = 48 + draw.textlength(prefix, font=font) + draw.textlength(header, font=font) / 2
        x = 48 if i == 0 else center - draw.textlength(value, font=font) / 2
        draw.text((x, 735), value, font=font, fill="black")

    labels = (
        ("Taxable amount", "VAT (5%) (AED)", "Total including VAT")
        if case.layout == "alternative" else ("Subtotal", "Total VAT", "Grand total")
    )
    totals = (case.subtotal, case.vat, case.total)
    for (key, y), label, total_fils in zip(TOTAL_ROWS, labels, totals, strict=True):
        prefix = f"{label}: "
        currency = "" if label.endswith("(AED)") else "AED "
        line(page, y, prefix + currency + amount(total_fils))
        x = 48 + draw.textlength(prefix + currency, font=font)
        left, top, right, bottom = draw.textbbox((x, y), amount(total_fils), font=font)
        regions.append(Region(
            key, page, left / SIZE[0], top / SIZE[1],
            (right - left) / SIZE[0], (bottom - top) / SIZE[1],
        ))
    if case.degraded:
        # Deliberately hide evidence rather than depending on an arbitrary blur threshold.
        draw.rectangle((0, 675, SIZE[0], 965), fill="white")
        images[page] = images[page].filter(ImageFilter.GaussianBlur(8))
        regions.clear()
    pages = []
    for i, image in enumerate(images):
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        pages.append(VisionPage(i, "image/png", buffer.getvalue(), *SIZE))
    return Rendered(tuple(pages), tuple(regions))


def write_fixture(case: Case, rendered: Rendered, destination: Path) -> str:
    """Write uploadable PNG/PDF, not an application upload or PDF canonicalization test."""
    destination.mkdir(parents=True, exist_ok=True)
    if case.layout == "multipage":
        path = destination / f"{case.id}.pdf"
        images = [Image.open(BytesIO(p.content)).convert("RGB") for p in rendered.pages]
        try:
            images[0].save(path, format="PDF", save_all=True, append_images=images[1:])
        finally:
            for image in images:
                image.close()
    else:
        path = destination / f"{case.id}.png"
        path.write_bytes(rendered.pages[0].content)
    return path.name
