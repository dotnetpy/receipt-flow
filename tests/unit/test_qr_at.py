from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given

from receipt_flow.domain.models import ExtractionSource
from receipt_flow.domain.validation import sum_lines
from receipt_flow.errors import QrPayloadError
from receipt_flow.extraction.qr_at import parse_qr_payload, qr_to_receipt
from tests.fixtures.synthetic import SyntheticInvoice, invoices

SUPPLIER = "501234560"
BUYER = "509876544"


def payload(**overrides: str) -> str:
    fields = {
        "A": SUPPLIER, "B": BUYER, "C": "PT", "D": "FT", "E": "N", "F": "20240131",
        "G": "FT A/12", "H": "ABCD1234-12", "I1": "PT", "I7": "100.00", "I8": "23.00",
        "N": "23.00", "O": "123.00", "Q": "abcd", "R": "9999",
    }  # fmt: skip
    fields.update(overrides)
    return "*".join(f"{key}:{value}" for key, value in fields.items() if value != "")


def test_parses_core_fields():
    qr = parse_qr_payload(payload())
    assert qr.issuer_nif == SUPPLIER
    assert qr.buyer_nif == BUYER
    assert qr.document_type == "FT"
    assert qr.document_id == "FT A/12"
    assert qr.atcud == "ABCD1234-12"
    assert qr.issue_date == date(2024, 1, 31)
    assert qr.total == Decimal("123.00")
    assert qr.total_vat == Decimal("23.00")


def test_builds_one_line_per_rate_class_and_region():
    qr = parse_qr_payload(
        payload(I2="5.00", I3="10.00", I4="0.60", J1="PT-AC", J7="20.00", J8="3.20")
    )
    categories = [line.category for line in qr.vat_lines]
    assert categories == ["PT:exempt", "PT:reduced", "PT:normal", "PT-AC:normal"]


def test_non_taxable_and_stamp_duty_become_lines():
    qr = parse_qr_payload(payload(L="7.00", M="0.40"))
    extra = {line.category: line for line in qr.vat_lines}
    assert extra["non_taxable"].base == Decimal("7.00")
    assert extra["stamp_duty"].vat == Decimal("0.40")


def test_region_zero_means_no_vat_lines():
    qr = parse_qr_payload(payload(I1="0", I7="", I8="", N="0.00", O="10.00"))
    assert qr.vat_lines == ()


@pytest.mark.parametrize("key", ["A", "B", "D", "F", "G", "H", "N", "O"])
def test_missing_mandatory_field_is_rejected(key):
    with pytest.raises(QrPayloadError, match=key):
        parse_qr_payload(payload(**{key: ""}))


@pytest.mark.parametrize("raw", ["not a qr", "A:1*broken", "*A:1"])
def test_malformed_chunks_are_rejected(raw):
    with pytest.raises(QrPayloadError, match="malformed"):
        parse_qr_payload(raw)


@pytest.mark.parametrize(("key", "value"), [("F", "20241345"), ("O", "abc"), ("I7", "x")])
def test_invalid_values_are_rejected(key, value):
    with pytest.raises(QrPayloadError, match="invalid QR value"):
        parse_qr_payload(payload(**{key: value}))


def test_qr_to_receipt_marks_every_field_as_qr_with_full_confidence():
    data = qr_to_receipt(parse_qr_payload(payload()))
    present = [getattr(data, name) for name in data.field_names()]
    extracted = [value for value in present if value is not None]
    assert len(extracted) == 10  # 9 QR fields + currency (AT QR invoices are in EUR)
    assert {(f.source, f.confidence) for f in extracted} == {(ExtractionSource.QR, 1.0)}
    assert data.supplier_name is None


@given(invoices())
def test_synthetic_payloads_round_trip(invoice: SyntheticInvoice):
    qr = parse_qr_payload(invoice.qr_payload())
    assert qr.issuer_nif == invoice.supplier_nif
    assert qr.issue_date == invoice.issue_date
    assert qr.total == invoice.total
    assert qr.total_vat == invoice.total_vat
    assert sum_lines(qr.vat_lines) == qr.total
