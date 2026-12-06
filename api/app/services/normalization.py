"""Shared supplier/invoice-identity normalization (contract 26, section 2).

Normalized values are matching aids only; source display text is never rewritten.
"""

from __future__ import annotations

import re
import unicodedata

# Arabic-Indic (U+0660..) and Eastern Arabic-Indic (U+06F0..) digits -> ASCII.
_DIGIT_MAP = {ord(c): str(i) for i, c in enumerate("٠١٢٣٤٥٦٧٨٩")}
_DIGIT_MAP.update({ord(c): str(i) for i, c in enumerate("۰۱۲۳۴۵۶۷۸۹")})

_TRN_LABEL = re.compile(
    r"(tax\s*registration\s*(number|no\.?)|\btrn\b"
    r"|الرقم\s*الضريبي|رقم\s*التسجيل\s*الضريبي)",
    re.IGNORECASE,
)
# Separators removed from a TRN: whitespace (incl. NBSP), dashes, dots, colons,
# slashes, underscores and invisible bidi marks.
_TRN_SEPARATORS = re.compile(r"[\s\-\u2010-\u2015.:/_\u200e\u200f\u061c\u2066-\u2069]+")
_TRN_VALID = re.compile(r"[0-9]{15}")

_TATWEEL = "\u0640"
_HARAKAT = re.compile("[\u064b-\u065f\u0670]")
_ALEF_VARIANTS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا"})
_FINAL_ALEF_MAKSURA = re.compile(r"ى(?=\s|$)")


def to_ascii_digits(text: str) -> str:
    """NFKC-normalize and map Arabic digit forms to ASCII digits."""
    return unicodedata.normalize("NFKC", text).translate(_DIGIT_MAP)


def normalize_trn(raw: str | None) -> str | None:
    """Return the 15-digit TRN (leading zeroes preserved) or None if invalid/absent."""
    if raw is None:
        return None
    text = _TRN_LABEL.sub("", to_ascii_digits(raw))
    text = _TRN_SEPARATORS.sub("", text)
    return text if _TRN_VALID.fullmatch(text) else None


def normalize_supplier_name(raw: str | None) -> str | None:
    """Conservatively normalize a supplier name; None when nothing remains.

    Legal-form suffixes (LLC, L.L.C., PJSC, ذ.م.م) are preserved, never stripped or
    transliterated. Dotted forms collapse to separated letters ("l l c") and therefore
    deliberately do not equal "llc". Letters such as ة and ه are never equated.
    """
    if raw is None:
        return None
    text = to_ascii_digits(raw).casefold()
    text = text.replace(_TATWEEL, "")
    text = _HARAKAT.sub("", text)
    text = text.translate(_ALEF_VARIANTS)
    text = "".join(
        " " if (ch.isspace() or unicodedata.category(ch)[0] in "PSZC") else ch for ch in text
    )
    # Normalize punctuation before final ى so a following comma or symbol does not
    # prevent conversion of a word-final Alef Maqsura.
    text = _FINAL_ALEF_MAKSURA.sub("ي", text)
    text = " ".join(text.split())
    return text or None


def normalize_invoice_number(raw: str | None) -> str | None:
    """Matching form of an invoice number: NFKC, ASCII digits, casefold, no whitespace.

    Other punctuation is kept so that distinct numbers are never equated.
    """
    if raw is None:
        return None
    text = "".join(to_ascii_digits(raw).casefold().split())
    return text or None


def supplier_key(trn: str | None, name: str | None) -> str | None:
    """trn:<15 digits> if the TRN is valid, else name:<normalized name>, else None."""
    valid_trn = normalize_trn(trn)
    if valid_trn is not None:
        return f"trn:{valid_trn}"
    normalized_name = normalize_supplier_name(name)
    if normalized_name is not None:
        return f"name:{normalized_name}"
    return None
