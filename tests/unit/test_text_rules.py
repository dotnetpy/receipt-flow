from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from receipt_flow.extraction.text_rules import (
    DOUBTFUL,
    LIKELY,
    MESSAGE_DATE_CONFIDENCE,
    extract_from_text,
    looks_like_purchase,
)
from tests.fixtures.synthetic import nifs, purchase_text

TODAY = date(2024, 3, 15)
NIF = "501234560"
OTHER_NIF = "509876544"


def test_extracts_the_canonical_message():
    data = extract_from_text(
        f"10 sacos cimento, Loja Exemplo, 45,90€, NIF {NIF}", message_date=TODAY
    )
    assert data.supplier_nif is not None
    assert data.supplier_nif.value == NIF
    assert data.supplier_nif.confidence == 1.0
    assert data.total is not None
    assert data.total.value == Decimal("45.90")
    assert data.supplier_name is not None
    assert data.supplier_name.value == "Loja Exemplo"
    assert data.supplier_name.confidence == DOUBTFUL


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("€ 12,50", "12.50"),
        ("12.50 EUR", "12.50"),
        ("custou 3 euros", "3.00"),
        ("1.234,56€", "1234.56"),
    ],
)
def test_amount_formats(text, expected):
    data = extract_from_text(text, message_date=TODAY)
    assert data.total is not None
    assert data.total.value == Decimal(expected)


def test_several_amounts_take_the_largest_with_doubt():
    data = extract_from_text("tijolo 10€ cimento 20€", message_date=TODAY)
    assert data.total is not None
    assert (data.total.value, data.total.confidence) == (Decimal("20.00"), DOUBTFUL)


def test_total_keyword_raises_confidence_with_several_amounts():
    data = extract_from_text("iva 2€, total 12€", message_date=TODAY)
    assert data.total is not None
    assert data.total.confidence == LIKELY


def test_several_nifs_are_doubtful():
    data = extract_from_text(f"{NIF} ou {OTHER_NIF}", message_date=TODAY)
    assert data.supplier_nif is not None
    assert data.supplier_nif.confidence == DOUBTFUL


def test_nif_without_keyword_is_likely():
    data = extract_from_text(f"PT {NIF}", message_date=TODAY)
    assert data.supplier_nif is not None
    assert data.supplier_nif.confidence == LIKELY


def test_invalid_nif_is_ignored():
    assert extract_from_text("NIF 123456780", message_date=TODAY).supplier_nif is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("comprado a 03/02/2024", date(2024, 2, 3)),
        ("dia 3-2-24", date(2024, 2, 3)),
        ("31/02/2024 ou 01.03.2024", date(2024, 3, 1)),
        ("ontem", date(2024, 3, 14)),
        ("anteontem", date(2024, 3, 13)),
        ("hoje", TODAY),
    ],
)
def test_dates(text, expected):
    found = extract_from_text(text, message_date=TODAY).issue_date
    assert found is not None
    assert found.value == expected


def test_missing_date_falls_back_to_message_date():
    found = extract_from_text("cimento 5€", message_date=TODAY).issue_date
    assert found is not None
    assert (found.value, found.confidence) == (TODAY, MESSAGE_DATE_CONFIDENCE)


@pytest.mark.parametrize("text", ["areia, NIF 501234560", "areia, hoje", "areia, 5€", "só areia"])
def test_store_is_not_guessed_from_keywords_amounts_or_first_segment(text):
    assert extract_from_text(text, message_date=TODAY).supplier_name is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("cimento 45,90€", True),
        (f"NIF {NIF}", True),
        ("bom dia a todos", False),
        ("obra 12", False),
    ],
)
def test_looks_like_purchase(text, expected):
    assert looks_like_purchase(text) is expected


@given(nifs(), st.decimals(min_value=Decimal("0.01"), max_value=Decimal(99999), places=2))
def test_synthetic_messages_round_trip(nif, total):
    data = extract_from_text(purchase_text("areia", "Loja", total, nif), message_date=TODAY)
    assert data.supplier_nif is not None
    assert data.supplier_nif.value == nif
    assert data.total is not None
    assert data.total.value == total
