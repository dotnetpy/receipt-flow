from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from receipt_flow.domain.money import parse_amount, quantize


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("45,90", "45.90"),
        ("45.90", "45.90"),
        ("45,90€", "45.90"),
        ("€ 1.234,56", "1234.56"),
        ("1,234.56", "1234.56"),
        ("1234", "1234.00"),
        ("12.30 EUR", "12.30"),
        ("0,005", "0.01"),
        ("1,234", "1.23"),
        ("1.234", "1234.00"),
    ],
)
def test_parse_amount_accepts_pt_and_machine_notation(text, expected):
    assert parse_amount(text) == Decimal(expected)


@pytest.mark.parametrize("text", ["", "abc", "-5", "1,2,3", "€"])
def test_parse_amount_rejects_non_amounts(text):
    with pytest.raises(ValueError, match="not an amount"):
        parse_amount(text)


def test_quantize_rounds_half_up():
    assert quantize(Decimal("2.345")) == Decimal("2.35")
    assert quantize(Decimal("2.344")) == Decimal("2.34")


@given(st.decimals(min_value=0, max_value=10**9, places=2))
def test_parse_amount_round_trips_pt_notation(amount):
    assert parse_amount(f"{amount:.2f}".replace(".", ",")) == amount
