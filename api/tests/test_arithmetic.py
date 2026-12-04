from decimal import Decimal

from app.services.arithmetic import (
    LineItem,
    recompute_invoice,
    recompute_line,
    round_half_up,
    within_tolerance,
)


def test_round_half_up() -> None:
    assert round_half_up(Decimal("0.5")) == 1
    assert round_half_up(Decimal("1.5")) == 2
    assert round_half_up(Decimal("2.49")) == 2
    assert round_half_up(Decimal("-0.5")) == -1


def test_line_vat_rounds_half_up_per_line() -> None:
    # 10 fils * 5% = 0.5 -> 1 ; 30 fils * 5% = 1.5 -> 2
    assert recompute_line(0, LineItem(taxable_amount_fils=10, vat_rate=Decimal(5))).vat_fils == 1
    assert recompute_line(0, LineItem(taxable_amount_fils=30, vat_rate=Decimal(5))).vat_fils == 2


def test_taxable_prefers_quantity_times_unit_price() -> None:
    line = LineItem(quantity=Decimal("2.5"), unit_price_fils=1001, taxable_amount_fils=1, vat_rate=Decimal(5))
    result = recompute_line(0, line)
    assert result.taxable_fils == 2503  # 2502.5 rounded half up
    assert result.taxable_source == "quantity_x_unit_price"


def test_sum_of_rounded_lines_not_rounded_sum() -> None:
    lines = (LineItem(taxable_amount_fils=10, vat_rate=Decimal(5)),) * 2
    # per line 0.5 -> 1 each => 2 (a rounded sum would give 1)
    assert recompute_invoice(lines).vat_total_fils == 2


def test_unknown_inputs_are_never_zero() -> None:
    result = recompute_invoice((LineItem(taxable_amount_fils=1000, vat_rate=None),))
    assert not result.complete and result.vat_total_fils is None
    assert not recompute_invoice(()).complete
    assert recompute_line(0, LineItem(vat_rate=Decimal(5))).taxable_source == "unavailable"


def test_tolerance_boundary() -> None:
    assert within_tolerance(1000, 1001, 1)
    assert within_tolerance(1000, 999, 1)
    assert not within_tolerance(1000, 1002, 1)
