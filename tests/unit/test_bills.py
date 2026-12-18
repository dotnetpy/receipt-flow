from decimal import Decimal

import pytest

from receipt_flow.domain.models import ExtractedField, ExtractionSource, ReceiptData, VatLine
from receipt_flow.errors import ValidationError
from receipt_flow.pipeline.bills import build_lines, implied_rate, match_tax
from tests.fixtures.pipeline import TAXES

QR = ExtractionSource.QR


@pytest.mark.parametrize(
    ("line", "tax_id"),
    [
        (VatLine(Decimal(100), Decimal(23)), 3),
        (VatLine(Decimal("10.01"), Decimal("1.30")), 2),  # 12.99% after rounding
        (VatLine(Decimal(100), Decimal(0)), 4),
        (VatLine(Decimal(100), Decimal(0), rate=Decimal(6)), 1),
        (VatLine(Decimal(100), Decimal(21)), None),
        (VatLine(Decimal(0), Decimal(1)), None),
    ],
)
def test_match_tax(line, tax_id):
    tax = match_tax(line, TAXES)
    assert (None if tax is None else tax.tax_id) == tax_id


def test_implied_rate_of_zero_base_is_unknown():
    assert implied_rate(VatLine(Decimal(0), Decimal(1))) is None


def test_lines_per_vat_line_with_stamp_duty_untaxed():
    data = ReceiptData(
        vat_lines=ExtractedField(
            (
                VatLine(Decimal(100), Decimal(23), category="PT:normal"),
                VatLine(Decimal(0), Decimal("0.40"), category="stamp_duty"),
            ),
            QR,
        )
    )
    lines = build_lines(data, TAXES)
    assert [(line.description, line.amount, line.tax_ids) for line in lines] == [
        ("Compra (PT:normal)", Decimal("100.00"), (3,)),
        ("Compra (stamp_duty)", Decimal("0.40"), ()),
    ]


def test_single_line_from_totals():
    data = ReceiptData(
        total=ExtractedField(Decimal("12.30"), QR), total_vat=ExtractedField(Decimal("2.30"), QR)
    )
    (line,) = build_lines(data, TAXES)
    assert (line.description, line.amount, line.tax_ids) == ("Compra", Decimal("10.00"), (3,))


def test_unknown_rate_fails():
    data = ReceiptData(vat_lines=ExtractedField((VatLine(Decimal(100), Decimal(21)),), QR))
    with pytest.raises(ValidationError, match="no purchase tax"):
        build_lines(data, TAXES)


def test_untaxed_line_without_zero_tax_has_no_taxes():
    data = ReceiptData(vat_lines=ExtractedField((VatLine(Decimal(5), Decimal(0)),), QR))
    (line,) = build_lines(data, TAXES[:3])
    assert line.tax_ids == ()


def test_missing_amounts_fail():
    with pytest.raises(ValidationError, match="cannot build"):
        build_lines(ReceiptData(total=ExtractedField(Decimal(1), QR)), TAXES)
