"""Conservative exact same-line role-anchored matches, not factual verification."""

import math
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from app.integrations.ocr_tesseract import OCRPage, OCRWord
from app.schemas.extraction import InvoiceExtraction

_DIGITS = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٬٫−",
    "01234567890123456789,.-",
)
_MONEY = re.compile(r"(-?)([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.([0-9]{1,2}))?")
_ISO_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?$")
_UAE_DATE = re.compile(
    r"^(\d{1,2})\s*/\s*(\d{1,2})(?:\s*/\s*|\s+)(\d{4})"
    r"(?:\s+\d{1,2}:\d{2}(?::\d{2})?)?$"
)
Kind = Literal["text", "money", "date"]


def _normalize(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).translate(_DIGITS)
    return " ".join("".join(c for c in value if unicodedata.category(c) != "Cf").split())


def _label(value: str) -> str:
    return _normalize(value).casefold().strip(" :#")


def _money(value: str) -> int | None:
    text = _normalize(value).casefold()
    for currency in ("aed", "د.إ.", "د.إ"):
        if text.startswith(currency):
            text = text[len(currency):].strip()
            break
        if text.endswith(currency):
            text = text[:-len(currency)].strip()
            break
    matched = _MONEY.fullmatch(text)
    if not matched:
        return None
    sign, whole, fraction = matched.groups()
    digits = whole.replace(",", "")
    if len(digits) > 18:
        return None
    fils = int(digits) * 100 + int((fraction or "").ljust(2, "0"))
    return -fils if sign else fils


@dataclass(frozen=True, slots=True)
class FieldBox:
    field_key: str
    page: int
    x: float
    y: float
    width: float
    height: float
    confidence: float


@dataclass(frozen=True, slots=True)
class _Target:
    key: str
    value: str | int | date | None
    labels: tuple[str, ...]
    kind: Kind = "text"
    uae_day_first: bool = False


_SUBTOTAL_ALIASES = (
    "subtotal", "sub total", "total before vat", "total excluding vat",
    "total excl vat", "total excl. vat", "total without vat", "w/o vat",
    "without vat", "taxable amount", "total taxable amount",
    "المجموع الفرعي", "الإجمالي قبل الضريبة",
)
_VAT_ALIASES = (
    "vat total", "total vat", "vat amount", "total vat amount",
    "value added tax", "vat", "vat val", "vat val.", "vat 5%", "vat (5%)",
    "vat @ 5%", "إجمالي الضريبة", "ضريبة القيمة المضافة",
)
_GRAND_ALIASES = (
    "grand total", "total including vat", "total incl vat", "total incl. vat",
    "total inclusive of vat", "total amount including vat", "total with vat",
    "with vat", "total in", "total in aed", "الإجمالي شامل الضريبة",
)
# VAT roles must be exact; an arbitrary numeric row or a generic 'Total' is not enough.
_CURRENCY_SUFFIX = re.compile(r"\s*\((aed|د\.إ\.?)\)$", re.IGNORECASE)


def _money_label(value: str) -> tuple[str, bool]:
    label = _label(value)
    match = _CURRENCY_SUFFIX.search(label)
    if match:
        return label[:match.start()].strip(), True
    match = re.search(r"\s+(?:aed|د\.إ\.?)$", label, re.IGNORECASE)
    if match:
        return label[:match.start()].strip(), True
    return label, False


def _targets(candidate: InvoiceExtraction) -> list[_Target]:
    result: list[_Target] = []

    def add(
        key: str, value: str | int | date | None, labels: tuple[str, ...],
        kind: Kind = "text", *, uae_day_first: bool = False,
    ) -> None:
        result.append(_Target(key, value, labels, kind, uae_day_first))

    add("invoice_number", candidate.invoice_number,
        ("invoice no", "invoice number", "bill #", "bill no", "bill no.",
         "bill number", "رقم الفاتورة"))
    supplier_trn = _normalize(candidate.supplier.trn or "").replace(" ", "").replace("-", "")
    uae_day_first = (
        candidate.currency == "AED" and len(supplier_trn) == 15
        and supplier_trn.isascii() and supplier_trn.isdigit()
    )
    add("invoice_date", candidate.invoice_date,
        ("invoice date", "date", "تاريخ الفاتورة", "تاريخ"), "date",
        uae_day_first=uae_day_first)
    add("supplier.name", candidate.supplier.name,
        ("supplier", "seller", "supplier name", "اسم المورد"))
    add("buyer.name", candidate.buyer.name,
        ("buyer", "customer", "buyer name", "اسم المشتري"))
    add("supplier.address", candidate.supplier.address,
        ("supplier address", "seller address", "عنوان المورد"))
    add("buyer.address", candidate.buyer.address,
        ("buyer address", "customer address", "عنوان المشتري"))
    add("supplier.trn", candidate.supplier.trn,
        ("supplier trn", "seller trn", "supplier tax registration number", "الرقم الضريبي للمورد"))
    add("buyer.trn", candidate.buyer.trn,
        ("buyer trn", "customer trn", "buyer tax registration number", "الرقم الضريبي للمشتري"))
    if candidate.currency == "AED":
        add("subtotal_fils", candidate.subtotal_fils,
            _SUBTOTAL_ALIASES, "money")
        add("total_vat_fils", candidate.total_vat_fils,
            _VAT_ALIASES, "money")
        add("grand_total_fils", candidate.grand_total_fils,
            _GRAND_ALIASES, "money")
    return result


def _matches(value: str, target: _Target) -> bool:
    if target.value is None or target.value == "":
        return False
    if target.kind == "money":
        return _money(value) == target.value
    if target.kind == "date":
        if not isinstance(target.value, date):
            return False
        text = _normalize(value)
        iso = _ISO_DATE.fullmatch(text)
        if iso:
            try:
                return date.fromisoformat(iso.group(1)) == target.value
            except ValueError:
                return False
        if not target.uae_day_first:
            return False
        day_first = _UAE_DATE.fullmatch(text)
        if not day_first:
            return False
        day, month, year = (int(part) for part in day_first.groups())
        try:
            return date(year, month, day) == target.value
        except ValueError:
            return False
    return isinstance(target.value, str) and (
        _normalize(value).casefold() == _normalize(target.value).casefold()
    )


def _lines(page: OCRPage) -> list[list[OCRWord]]:
    grouped: dict[tuple[int, int, int], list[OCRWord]] = defaultdict(list)
    for word in page.words:
        grouped[(word.block, word.paragraph, word.line)].append(word)
    valid: list[list[OCRWord]] = []
    for row in grouped.values():
        ordered = sorted(row, key=lambda word: word.number)
        if [word.number for word in ordered] != list(range(1, len(ordered) + 1)):
            continue
        if any(
            min(word.left, word.top) < 0 or min(word.width, word.height) <= 0
            or word.left + word.width > page.width_px
            or word.top + word.height > page.height_px
            or not math.isfinite(word.confidence) or not 0 <= word.confidence <= 100
            for word in ordered
        ):
            continue
        valid.append(ordered)
    return valid


def _text(words: list[OCRWord]) -> str:
    return " ".join(word.text for word in words)


def _box(target: _Target, page: OCRPage, words: list[OCRWord], confidence: float) -> FieldBox:
    left = min(word.left for word in words)
    top = min(word.top for word in words)
    right = max(word.left + word.width for word in words)
    bottom = max(word.top + word.height for word in words)
    return FieldBox(
        target.key, page.index, left / page.width_px, top / page.height_px,
        (right - left) / page.width_px, (bottom - top) / page.height_px, confidence / 100,
    )


FieldStatus = Literal[
    "corroborated", "missing", "not_observed", "conflict", "ambiguous", "low_confidence",
]


@dataclass(frozen=True, slots=True)
class FieldObservation:
    field_key: str
    status: FieldStatus
    box: FieldBox | None = None
    explicit_aed: bool = False
    can_reread: bool = False
    # Minimum Tesseract word score (0–100) on the unique matched source line.
    # This is an OCR engine score, not a calibrated probability.
    confidence_pct: float | None = None


def _explicit_aed(value: str) -> bool:
    text = _normalize(value).casefold()
    return any(
        text.startswith(currency) or text.endswith(currency)
        for currency in ("aed", "د.إ.", "د.إ")
    ) and _money(value) is not None


def _split_money_rows(
    page: OCRPage, labels: set[str],
) -> list[tuple[OCRPage, list[OCRWord], float, bool]]:
    """Pair separately segmented label/amount only on a unique physical row."""
    rows = _lines(page)
    matches: list[tuple[OCRPage, list[OCRWord], float, bool]] = []
    for label_row in rows:
        label, currency = _money_label(_text(label_row))
        if label not in labels:
            continue
        top = min(w.top for w in label_row)
        bottom = max(w.top + w.height for w in label_row)
        left = min(w.left for w in label_row)
        right = max(w.left + w.width for w in label_row)
        neighbors = []
        for row in rows:
            if row is label_row:
                continue
            row_top = min(w.top for w in row)
            row_bottom = max(w.top + w.height for w in row)
            overlap = min(bottom, row_bottom) - max(top, row_top)
            if overlap >= 0.6 * min(bottom - top, row_bottom - row_top):
                neighbors.append(row)
        # An unresolved standalone label still counts as an occurrence. It must
        # not disappear when another row happens to agree with the model.
        unresolved: tuple[OCRPage, list[OCRWord], float, bool] = (
            page, [], min(w.confidence for w in label_row), currency,
        )
        if len(neighbors) != 1:
            matches.append(unresolved)
            continue
        amount = neighbors[0]
        amount_left = min(w.left for w in amount)
        amount_right = max(w.left + w.width for w in amount)
        if not (right <= amount_left or amount_right <= left):
            matches.append(unresolved)
            continue
        if _money(_text(amount)) is None:
            matches.append(unresolved)
            continue
        # Same original canonical page, all words must pass the existing threshold.
        matches.append((
            page, amount, min(w.confidence for w in [*label_row, *amount]), currency,
        ))
    return matches


def observe_fields(
    candidate: InvoiceExtraction, pages: tuple[OCRPage, ...], *, min_confidence: float,
) -> tuple[FieldObservation, ...]:
    if (
        isinstance(min_confidence, bool) or not math.isfinite(min_confidence)
        or not 0 < min_confidence <= 100
        or any(page.index != i or min(page.width_px, page.height_px) <= 0
               for i, page in enumerate(pages))
    ):
        raise ValueError("Invalid alignment input or confidence threshold")
    result: list[FieldObservation] = []
    # A recognized table header describes column roles, not observed invoice values.
    # In particular its trailing "VAT amount" is not a second invoice VAT total.
    # Keep these same header rows available to observe_line_table; only exclude
    # exact whole-header matches here. Unrecognized or actual conflicting rows
    # still count, including low-confidence and nonmatching values.
    lines = [
        (page, row) for page in pages for row in _lines(page)
        if _header_groups(row) is None
    ]
    for target in _targets(candidate):
        labels = {_label(label) for label in target.labels}
        occurrences: list[tuple[OCRPage, list[OCRWord], float, bool]] = []
        for page, row in lines:
            # A complete money label without its value belongs exclusively to
            # the split-row matcher, not to the inline prefix/suffix matcher.
            if target.kind == "money" and _money_label(_text(row))[0] in labels:
                continue
            # Longest exact label on each side wins (e.g. VAT total, VAT (AED)).
            # A distinct matching row still makes the field ambiguous.
            for reverse in (False, True):
                for size in range(len(row) - 1, 0, -1):
                    label_words, value_words = (
                        (row[-size:], row[:-size]) if reverse else (row[:size], row[size:])
                    )
                    raw_label = _text(label_words)
                    label, currency_in_label = (
                        _money_label(raw_label) if target.kind == "money"
                        else (_label(raw_label), False)
                    )
                    if label in labels:
                        occurrences.append((
                            page, value_words, min(w.confidence for w in row), currency_in_label,
                        ))
                        break
        if target.kind == "money":
            for page in pages:
                occurrences.extend(_split_money_rows(page, labels))
        if len(occurrences) > 1:
            result.append(FieldObservation(target.key, "ambiguous"))
            continue
        missing = target.value is None or target.value == ""
        if not occurrences:
            status: FieldStatus = "missing" if missing else "not_observed"
            result.append(FieldObservation(target.key, status))
            continue
        page, words, confidence, currency_in_label = occurrences[0]
        text = _text(words)
        if confidence < min_confidence:
            result.append(
                FieldObservation(
                    target.key, "low_confidence", confidence_pct=confidence,
                )
            )
        elif missing or not _matches(text, target):
            readable = bool(text.strip()) and (target.kind != "money" or _money(text) is not None)
            result.append(FieldObservation(
                target.key,
                "missing" if missing else "conflict",
                can_reread=readable,
                confidence_pct=confidence,
            ))
        else:
            result.append(FieldObservation(
                target.key, "corroborated", _box(target, page, words, confidence),
                explicit_aed=target.kind == "money" and (currency_in_label or _explicit_aed(text)),
                confidence_pct=confidence,
            ))
    return tuple(result)


def align_fields(
    candidate: InvoiceExtraction, pages: tuple[OCRPage, ...], *, min_confidence: float,
) -> tuple[FieldBox, ...]:
    return tuple(
        item.box for item in observe_fields(candidate, pages, min_confidence=min_confidence)
        if item.box is not None
    )


_HEADER_ROLES = (
    ("description", "item description", "item", "product"),
    ("quantity", "qty"),
    ("unit price", "unit price excl vat", "unit price excl. vat"),
    ("taxable amount", "net taxable amount", "amount excl vat", "amount excl. vat"),
    ("vat rate", "vat %", "vat rate %"),
    ("vat amount", "tax amount"),
)


def _header_groups(row: list[OCRWord]) -> list[list[OCRWord]] | None:
    # Only explicit role vocabulary, in the expected order; no inferred numeric columns.
    groups: list[list[OCRWord]] = []
    start = 0
    for role in _HEADER_ROLES:
        if start == len(row):
            break
        matches = [
            end for end in range(start + 1, min(len(row), start + 5) + 1)
            if _label(_text(row[start:end])) in role
        ]
        if not matches:
            return None
        end = max(matches)
        groups.append(row[start:end])
        start = end
    if start != len(row) or len(groups) not in (5, 6):
        return None
    return groups
_SUBTOTAL_LABELS = set(_SUBTOTAL_ALIASES)
_DECIMAL = re.compile(r"[0-9]{1,18}(?:\.[0-9]{1,12})?")


def _decimal_value(text: str, *, percent: bool = False) -> Decimal | None:
    value = _normalize(text)
    if percent:
        value = value.removesuffix("%").strip()
    return Decimal(value) if _DECIMAL.fullmatch(value) else None


def _left_to_right(row: list[OCRWord]) -> bool:
    return all(
        previous.left + previous.width <= current.left
        for previous, current in zip(row, row[1:], strict=False)
    )


def _header_boundaries(header: list[OCRWord]) -> tuple[float, ...] | None:
    groups = _header_groups(header)
    if groups is None:
        return None
    centers = [
        (group[0].left + group[-1].left + group[-1].width) / 2
        for group in groups
    ]
    return tuple(
        (a + b) / 2 for a, b in zip(centers, centers[1:], strict=False)
    )


def _cells_match_columns(row: list[OCRWord], boundaries: tuple[float, ...]) -> bool:
    numeric_columns = len(boundaries)
    if len(row) <= numeric_columns:
        return False
    # Require the entire description and each numeric word's center to be in
    # its corresponding independently labelled column. No fuzzy cell repair.
    if row[-numeric_columns - 1].left + row[-numeric_columns - 1].width > boundaries[0]:
        return False
    for index, word in enumerate(row[-numeric_columns:]):
        center = word.left + word.width / 2
        if center < boundaries[index]:
            return False
        if index + 1 < len(boundaries) and center >= boundaries[index + 1]:
            return False
    return True


@dataclass(frozen=True, slots=True)
class TableObservation:
    status: Literal["corroborated", "unsupported", "conflict", "low_confidence"]
    can_reread: bool = False


def observe_line_table(
    candidate: InvoiceExtraction, pages: tuple[OCRPage, ...], *, min_confidence: float,
) -> TableObservation:
    """Narrow MVP format: one complete labelled LTR table, no cross-page inference."""
    if len(pages) != 1:
        return TableObservation("unsupported")
    headers: list[tuple[OCRPage, list[OCRWord]]] = []
    for page in pages:
        headers.extend((page, row) for row in _lines(page) if _header_groups(row) is not None)
    if len(headers) != 1:
        return TableObservation("unsupported")
    page, header = headers[0]
    block, paragraph, start = header[0].block, header[0].paragraph, header[0].line
    rows = sorted(
        (row for row in _lines(page)
         if (row[0].block, row[0].paragraph) == (block, paragraph) and row[0].line > start),
        key=lambda row: row[0].line,
    )
    data: list[list[OCRWord]] = []
    boundary = False
    for offset, row in enumerate(rows, 1):
        if row[0].line != start + offset:
            return TableObservation("unsupported")
        if any(_money_label(_text(row[:i]))[0] in _SUBTOTAL_LABELS
               for i in range(1, len(row))):
            boundary = True
            break
        data.append(row)
    if not boundary or not data or not all(_left_to_right(row) for row in [header, *data]):
        return TableObservation("unsupported")
    boundaries = _header_boundaries(header)
    if boundaries is None or not all(_cells_match_columns(row, boundaries) for row in data):
        return TableObservation("unsupported")
    if any(word.confidence < min_confidence for row in [header, *data] for word in row):
        return TableObservation("low_confidence")
    if len(data) != len(candidate.line_items):
        return TableObservation("conflict", can_reread=True)
    numeric_columns = len(boundaries)
    for row, item in zip(data, candidate.line_items, strict=True):
        if len(row) <= numeric_columns:
            return TableObservation("unsupported")
        description = _normalize(_text(row[:-numeric_columns])).casefold()
        values = [word.text for word in row[-numeric_columns:]]
        quantity, price, taxable, rate = values[:4]
        money = (_money(price), _money(taxable))
        printed_vat = _money(values[4]) if numeric_columns == 5 else None
        if numeric_columns == 5 and (printed_vat is None or printed_vat < 0):
            return TableObservation("unsupported")
        numbers = (_decimal_value(quantity), _decimal_value(rate, percent=True))
        if any(value is None or value < 0 for value in (*money, *numbers)):
            return TableObservation("unsupported")
        if (
            not item.description or description != _normalize(item.description).casefold()
            or item.quantity is None or numbers[0] != Decimal(str(item.quantity))
            or item.vat_rate is None or numbers[1] != Decimal(str(item.vat_rate))
            or money != (item.unit_price_fils, item.taxable_amount_fils)
            or printed_vat != item.vat_amount_fils
        ):
            return TableObservation("conflict", can_reread=True)

    return TableObservation("corroborated")


def observe_receipt_line_table(
    candidate: InvoiceExtraction,
    pages: tuple[OCRPage, ...],
    *,
    min_confidence: float,
    rate_bps: int,
    subtotal_fils: int,
) -> TableObservation:
    """Verify a headerless thermal receipt's two-line item rows against OCR."""
    if len(pages) != 1 or pages[0].receipt is None or not candidate.line_items:
        return TableObservation("unsupported")

    groups: dict[int, list[list[OCRWord]]] = defaultdict(list)
    for row in _lines(pages[0]):
        groups[row[0].block].append(row)

    observed: list[tuple[str, Decimal, int, int, float]] = []
    low_confidence = False
    for rows in groups.values():
        ordered = sorted(rows, key=lambda row: min(word.top for word in row))
        for index, row in enumerate(ordered):
            tokens = [_normalize(word.text) for word in row]
            if len(tokens) < 2 or tokens[1].casefold() not in {"x", "×"}:
                continue
            if len(tokens) != 4 or index == 0:
                return TableObservation("unsupported")
            description_row = ordered[index - 1]
            description = _normalize(_text(description_row)).casefold()
            quantity = _decimal_value(tokens[0])
            unit_price = _money(tokens[2])
            taxable = _money(tokens[3])
            confidence = min(word.confidence for word in [*description_row, *row])
            if confidence < min_confidence:
                low_confidence = True
                continue
            if (
                not description or not _left_to_right(description_row)
                or not _left_to_right(row)
                or quantity is None or unit_price is None or taxable is None
                or min(unit_price, taxable) < 0 or quantity < 0
            ):
                return TableObservation("unsupported")
            description_bottom = max(word.top + word.height for word in description_row)
            values_top = min(word.top for word in row)
            max_height = max(word.height for word in [*description_row, *row])
            if values_top < description_bottom or values_top - description_bottom > 4 * max_height:
                return TableObservation("unsupported")
            observed.append((description, quantity, unit_price, taxable, confidence))

    if low_confidence:
        return TableObservation("low_confidence")
    if len(observed) != len(candidate.line_items):
        return TableObservation(
            "conflict" if observed else "unsupported",
            can_reread=bool(observed),
        )

    expected_rate = Decimal(rate_bps) / Decimal(100)
    for source, item in zip(observed, candidate.line_items, strict=True):
        description, quantity, unit_price, taxable, _confidence = source
        if (
            not item.description
            or description != _normalize(item.description).casefold()
            or item.quantity is None
            or quantity != Decimal(str(item.quantity))
            or unit_price != item.unit_price_fils
            or taxable != item.taxable_amount_fils
            or item.vat_rate is None
            or Decimal(str(item.vat_rate)) != expected_rate
        ):
            return TableObservation("conflict", can_reread=True)

    item_totals = [item.taxable_amount_fils for item in candidate.line_items]
    if any(value is None or value < 0 for value in item_totals):
        return TableObservation("conflict")
    if sum(value for value in item_totals if value is not None) != subtotal_fils:
        return TableObservation("conflict")
    return TableObservation("corroborated")
