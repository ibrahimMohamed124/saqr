from app.services.normalization import (
    normalize_invoice_number,
    normalize_supplier_name,
    normalize_trn,
    supplier_key,
)

TRN = "100123456700003"


def test_trn_plain_and_separators() -> None:
    assert normalize_trn(TRN) == TRN
    assert normalize_trn("100-1234-5670-0003") == TRN
    assert normalize_trn("100 123 456 700 003") == TRN


def test_trn_label_and_arabic_digits() -> None:
    assert normalize_trn("TRN: 100123456700003") == TRN
    assert normalize_trn("الرقم الضريبي: ١٠٠١٢٣٤٥٦٧٠٠٠٠٣") == TRN
    assert normalize_trn("۱۰۰۱۲۳۴۵۶۷۰۰۰۰۳") == TRN
    assert normalize_trn("ＴＲＮ： １００１２３４５６７００００３") == TRN
    assert normalize_trn("رقم التسجيل الضريبي - ١٠٠١٢٣٤٥٦٧٠٠٠٠٣") == TRN


def test_trn_preserves_leading_zeroes_and_rejects_invalid() -> None:
    assert normalize_trn("000123456700003") == "000123456700003"
    for bad in (None, "", "12345", "1001234567000031", "10012345670000A", "TRN"):
        assert normalize_trn(bad) is None


def test_name_arabic_normalization() -> None:
    assert normalize_supplier_name("أحمد") == normalize_supplier_name("احمد")
    assert normalize_supplier_name("إبراهيم") == normalize_supplier_name("ابراهيم")
    assert normalize_supplier_name("مُحَمَّد") == normalize_supplier_name("محمد")
    assert normalize_supplier_name("محـــمد") == normalize_supplier_name("محمد")
    assert normalize_supplier_name("مصطفى") == normalize_supplier_name("مصطفي")
    assert normalize_supplier_name("ABC  Trading,  Co.") == "abc trading co"


def test_name_handles_arabic_marks_and_word_final_ى_before_punctuation() -> None:
    assert normalize_supplier_name("فَتى،") == "فتي"
    assert normalize_supplier_name("آلاء؛") == "الاء"


def test_name_collapses_punctuation_symbol_runs_without_aliasing_letters() -> None:
    assert normalize_supplier_name("Acme--/ Trading @ Co.") == "acme trading co"
    assert normalize_supplier_name("شركة مدرسة") != normalize_supplier_name("شركة مدره")


def test_name_preserves_legal_suffixes_and_distinct_letters() -> None:
    assert normalize_supplier_name("Acme LLC") != normalize_supplier_name("Acme")
    assert normalize_supplier_name("Acme PJSC") != normalize_supplier_name("Acme LLC")
    assert normalize_supplier_name("شركة النور ذ.م.م") != normalize_supplier_name("شركة النور")
    assert normalize_supplier_name("مدرسة") != normalize_supplier_name("مدرسه")
    assert normalize_supplier_name("Acme L.L.C.") != normalize_supplier_name("Acme LLC")


def test_null_and_empty_identity() -> None:
    assert normalize_supplier_name(None) is None
    assert normalize_supplier_name("  - , . ") is None
    assert supplier_key(None, None) is None
    assert supplier_key("bad", "   ") is None


def test_supplier_key_prefers_valid_trn() -> None:
    assert supplier_key("100-1234-5670-0003", "Acme") == f"trn:{TRN}"
    assert supplier_key("not-a-trn", "Acme LLC") == "name:acme llc"
    assert supplier_key(None, "Acme LLC") == "name:acme llc"
    assert supplier_key("12345678901234", "شركة النور ذ.م.م") == "name:شركة النور ذ م م"


def test_invoice_number() -> None:
    assert normalize_invoice_number(" inv 00١ ") == "inv001"
    assert normalize_invoice_number("INV-1") != normalize_invoice_number("INV1")
    assert normalize_invoice_number("   ") is None
    assert normalize_invoice_number(None) is None
