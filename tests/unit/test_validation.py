from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given

from receipt_flow.domain.models import ErrorReason, ExtractedField, ExtractionSource, ReceiptData
from receipt_flow.domain.models import VatLine as Line
from receipt_flow.domain.policies import MissingBuyerNifPolicy, ProcessingPolicies
from receipt_flow.domain.validation import (
    FINAL_CONSUMER_NIF,
    ValidationSettings,
    duplicate_keys,
    validate_receipt,
)
from receipt_flow.extraction.qr_at import parse_qr_payload, qr_to_receipt
from tests.fixtures.synthetic import SyntheticInvoice, invoices

TODAY = date(2024, 6, 30)
RATES = frozenset({Decimal(6), Decimal(13), Decimal(23)})
SETTINGS = ValidationSettings(allowed_vat_rates=RATES)
POLICIES = ProcessingPolicies()
QR = ExtractionSource.QR


def qr_field[T](value: T) -> ExtractedField[T]:
    return ExtractedField(value, QR)


VALID = ReceiptData(
    supplier_nif=qr_field("501234560"),
    buyer_nif=qr_field("509876544"),
    issue_date=qr_field(date(2024, 6, 1)),
    vat_lines=qr_field((Line(Decimal("100.00"), Decimal("23.00"), Decimal(23)),)),
    total_vat=qr_field(Decimal("23.00")),
    total=qr_field(Decimal("123.00")),
)


def reasons(
    data: ReceiptData,
    *,
    today: date = TODAY,
    settings: ValidationSettings = SETTINGS,
    policies: ProcessingPolicies = POLICIES,
) -> list[ErrorReason]:
    issues = validate_receipt(data, today=today, settings=settings, policies=policies)
    return [issue.reason for issue in issues]


def test_valid_receipt_has_no_issues():
    assert reasons(VALID) == []


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"supplier_nif": qr_field("501234561")}, ErrorReason.INVALID_SUPPLIER_NIF),
        ({"supplier_nif": None}, ErrorReason.MISSING_SUPPLIER),
        ({"supplier_nif": None, "supplier_name": qr_field("  ")}, ErrorReason.MISSING_SUPPLIER),
        ({"buyer_nif": qr_field("123")}, ErrorReason.INVALID_BUYER_NIF),
        ({"buyer_nif": None}, ErrorReason.MISSING_BUYER_NIF),
        ({"buyer_nif": qr_field(FINAL_CONSUMER_NIF)}, ErrorReason.MISSING_BUYER_NIF),
        ({"issue_date": None}, ErrorReason.MISSING_DATE),
        ({"issue_date": qr_field(date(2024, 7, 1))}, ErrorReason.DATE_IN_FUTURE),
        ({"issue_date": qr_field(date(2023, 6, 29))}, ErrorReason.DATE_TOO_OLD),
        ({"total": None}, ErrorReason.MISSING_TOTAL),
        ({"vat_lines": None, "total_vat": None}, ErrorReason.MISSING_VAT),
        ({"total": qr_field(Decimal("123.03"))}, ErrorReason.TOTALS_MISMATCH),
        ({"total_vat": qr_field(Decimal("23.10"))}, ErrorReason.TOTALS_MISMATCH),
        (
            {"vat_lines": qr_field((Line(Decimal(100), Decimal(23), Decimal(21)),))},
            ErrorReason.UNKNOWN_VAT_RATE,
        ),
    ],
)
def test_each_rule_reports_its_reason(changes, expected):
    assert reasons(replace(VALID, **changes)) == [expected]


def test_supplier_name_alone_is_enough():
    assert reasons(replace(VALID, supplier_nif=None, supplier_name=qr_field("Loja"))) == []


def test_oldest_allowed_date_passes():
    assert reasons(replace(VALID, issue_date=qr_field(date(2023, 7, 1)))) == []


def test_total_within_tolerance_passes():
    assert reasons(replace(VALID, total=qr_field(Decimal("123.02")))) == []


def test_missing_buyer_nif_allowed_by_policy():
    policies = ProcessingPolicies(missing_buyer_nif=MissingBuyerNifPolicy.DRAFT_TAGGED)
    assert reasons(replace(VALID, buyer_nif=None), policies=policies) == []


def test_rates_are_not_checked_without_odoo_rates():
    odd_rate = replace(VALID, vat_lines=qr_field((Line(Decimal(100), Decimal(23), Decimal(21)),)))
    assert reasons(odd_rate, settings=ValidationSettings()) == []


def test_total_vat_alone_satisfies_vat_requirement():
    assert reasons(replace(VALID, vat_lines=None)) == []


def test_all_issues_are_reported_together():
    assert len(reasons(ReceiptData())) == 5


@given(invoices())
def test_synthetic_invoices_validate(invoice: SyntheticInvoice):
    data = qr_to_receipt(parse_qr_payload(invoice.qr_payload()))
    assert reasons(data, today=invoice.issue_date) == []


def test_duplicate_keys_normalize_values():
    data = replace(
        VALID, supplier_nif=qr_field("PT501234560"),
        document_number=qr_field(" ft a/1 "), atcud=qr_field("abc-1"),
    )  # fmt: skip
    keys = duplicate_keys(data, "sha")
    assert keys.file_sha256 == "sha"
    assert keys.supplier_document == ("501234560", "FT A/1")
    assert keys.atcud == "ABC-1"


def test_duplicate_keys_skip_unknown_parts():
    keys = duplicate_keys(replace(VALID, atcud=qr_field("  ")))
    assert (keys.file_sha256, keys.supplier_document, keys.atcud) == (None, None, None)


def test_foreign_vat_id_is_a_valid_supplier_and_needs_no_vat():
    data = replace(VALID, supplier_nif=qr_field("IE1234567QH"), vat_lines=None, total_vat=None)
    assert reasons(data) == []


def test_foreign_currency_is_reported():
    assert reasons(replace(VALID, currency=qr_field("GBP"))) == [ErrorReason.FOREIGN_CURRENCY]
    assert reasons(replace(VALID, currency=qr_field("eur"))) == []


def test_foreign_vat_charged_is_reported_first():
    data = replace(VALID, supplier_nif=qr_field("GB123456789"), total=qr_field(Decimal(1)))
    assert reasons(data)[0] is ErrorReason.FOREIGN_VAT_CHARGED


def test_foreign_vat_charged_by_total_only():
    data = replace(VALID, supplier_nif=qr_field("DE123456789"), vat_lines=None)
    assert reasons(data) == [ErrorReason.FOREIGN_VAT_CHARGED]
