"""Read-only preliminary arithmetic hints for a single live camera snapshot."""

import math
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Literal

from app.integrations.ocr_tesseract import OCRPage, OCRWord
from app.services.field_alignment import (
    _GRAND_ALIASES,
    _SUBTOTAL_ALIASES,
    _VAT_ALIASES,
    _explicit_aed,
    _header_groups,
    _label,
    _money,
    _money_label,
    _text,
)

PreviewField = Literal["total_vat_fils", "grand_total_fils"]


@dataclass(frozen=True)
class Amount:
    fils: int
    words: tuple[OCRWord, ...]
    explicit_rate: bool = False
    taxable: bool = False
    explicit_basis: bool = False


@dataclass(frozen=True)
class PreviewBox:
    field: PreviewField
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True)
class Preview:
    status: Literal["insufficient", "no_hint", "possible_mismatch"]
    boxes: tuple[PreviewBox, ...] = ()


# Reuse the canonical exact aliases; preview adds only explicit Arabic taxable/rate variants.
_TAXABLE = {
    "taxable amount", "total taxable amount", "المبلغ الخاضع للضريبة",
    "إجمالي المبلغ الخاضع للضريبة",
}
_RATE = {
    "vat (5%)", "vat 5%", "vat @ 5%",
    "ضريبة القيمة المضافة (5%)", "ضريبة القيمة المضافة 5%",
    "إجمالي الضريبة (5%)", "إجمالي الضريبة 5%",
}
_LABELS = {
    **{label: "base" for label in (*_SUBTOTAL_ALIASES, *_TAXABLE)},
    **{label: "vat" for label in (*_VAT_ALIASES, *_RATE)},
    **{label: "grand" for label in _GRAND_ALIASES},
}
_EXPLICIT_BASE = set(_SUBTOTAL_ALIASES) - {"subtotal", "sub total", "المجموع الفرعي"}
_EXPLICIT_BASE.update(_TAXABLE)
_EXPLICIT_GRAND = set(_GRAND_ALIASES) - {"grand total"}
# Conservative abstention, even if the adjustment amount cannot be read.
# Do not try to infer its sign, inclusion in the taxable basis, or tax treatment.
_ADJUSTMENT = re.compile(
    r"\b(?:shipping|freight|delivery|handling|discounts?|rebates?|coupons?|"
    r"fees?|surcharges?|adjustments?|rounding|credits?|deductions?|"
    r"charges?|deposits?|prepayments?|withholding|exempt|zero[- ]rated)\b"
    r"|خصم|خصومات|شحن|توصيل|رسوم|تخفيض|تسوية|تقريب|دفعة|إعفاء|معفى"
)


def _preview_label(words: list[OCRWord]) -> tuple[str, bool]:
    return _money_label(_text(words).replace("٪", "%"))


def inspect_frame(page: OCRPage) -> Preview:
    """Conservative unique physical-row, explicit AED totals; never a tax finding."""
    if min(page.width_px, page.height_px) <= 0:
        return Preview("insufficient")
    rows: dict[tuple[int, int, int], list[OCRWord]] = defaultdict(list)
    for word in page.words:
        rows[word.block, word.paragraph, word.line].append(word)
    candidates: dict[str, list[Amount | None]] = defaultdict(list)
    lines = [sorted(row, key=lambda word: word.number) for row in rows.values()]
    if any(_ADJUSTMENT.search(_label(_text(row))) for row in lines):
        return Preview("insufficient")
    lines = [row for row in lines if _header_groups(row) is None]

    def valid_words(row: list[OCRWord]) -> bool:
        return bool(row) and all(
            math.isfinite(word.confidence) and 75 <= word.confidence <= 100
            and min(word.left, word.top) >= 0
            and min(word.width, word.height) > 0
            and word.left + word.width <= page.width_px
            and word.top + word.height <= page.height_px
            for word in row
        ) and [word.number for word in row] == list(range(1, len(row) + 1))

    def physical_neighbors(row: list[OCRWord]) -> list[list[OCRWord]]:
        top = min(w.top for w in row)
        bottom = max(w.top + w.height for w in row)
        left = min(w.left for w in row)
        right = max(w.left + w.width for w in row)
        neighbors = []
        for other in lines:
            if other is row:
                continue
            ot = min(w.top for w in other)
            ob = max(w.top + w.height for w in other)
            if min(bottom, ob) - max(top, ot) >= 0.6 * min(bottom - top, ob - ot):
                neighbors.append(other)
        if len(neighbors) != 1:
            return []
        other = neighbors[0]
        # Arabic and other RTL layouts can place the amount on the left.
        if min(w.left for w in other) >= right or max(w.left + w.width for w in other) <= left:
            return neighbors
        return []

    for row in lines:
        # A whole standalone label is handled once; otherwise test both logical
        # word orders, since Tesseract can emit RTL amounts before their label.
        whole_label, whole_currency = _preview_label(row)
        matches: list[tuple[str, bool, list[OCRWord], bool]] = []
        if whole_label in _LABELS:
            neighbors = physical_neighbors(row)
            matches.append((
                whole_label, whole_currency, neighbors[0] if neighbors else [], True,
            ))
        else:
            for reverse in (False, True):
                for size in range(len(row) - 1, 0, -1):
                    label_words, amount_words = (
                        (row[-size:], row[:-size]) if reverse else (row[:size], row[size:])
                    )
                    label, currency = _preview_label(label_words)
                    if label in _LABELS:
                        matches.append((label, currency, amount_words, False))
                        break
        for label, currency_in_label, amount_words, separate in matches:
            role = _LABELS[label]
            raw = _text(amount_words)
            fils = _money(raw)
            valid = (
                (currency_in_label or _explicit_aed(raw))
                and fils is not None and 0 <= fils <= 10**12
                and valid_words(row)
                and (not separate or valid_words(amount_words))
            )
            if valid and fils is not None:
                numbers = tuple(
                    w for w in amount_words if _label(w.text) not in ("aed", "د.إ", "د.إ.")
                )
                candidates[role].append(Amount(
                    fils, numbers, label in _RATE, label in _TAXABLE,
                    label in _EXPLICIT_BASE or label in _EXPLICIT_GRAND,
                ))
            else:
                candidates[role].append(None)

    def single(role: str) -> Amount | None:
        values = candidates[role]
        return values[0] if len(values) == 1 else None

    base, vat, grand = single("base"), single("vat"), single("grand")
    if base is None or vat is None or grand is None:
        return Preview("insufficient")
    if base.taxable and vat.explicit_rate and abs(vat.fils - (base.fils * 5 + 50) // 100) > 1:
        field: PreviewField = "total_vat_fils"
        amount = vat
    elif abs(grand.fils - base.fils - vat.fils) > 1:
        if not base.explicit_basis and not grand.explicit_basis:
            return Preview("insufficient")
        field = "grand_total_fils"
        amount = grand
    else:
        return Preview("no_hint")
    if not amount.words:
        return Preview("insufficient")
    left = min(w.left for w in amount.words)
    top = min(w.top for w in amount.words)
    right = max(w.left + w.width for w in amount.words)
    bottom = max(w.top + w.height for w in amount.words)
    return Preview("possible_mismatch", (PreviewBox(
        field, left / page.width_px, top / page.height_px,
        (right - left) / page.width_px, (bottom - top) / page.height_px,
    ),))
