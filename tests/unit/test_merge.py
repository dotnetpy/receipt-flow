from datetime import date
from decimal import Decimal

from receipt_flow.domain.models import ExtractedField, ExtractionSource, ReceiptData, VatLine
from receipt_flow.extraction.merge import fields_to_escalate, merge_layers

QR = ExtractionSource.QR
DOCINTEL = ExtractionSource.DOCINTEL
GEMINI = ExtractionSource.GEMINI


def test_first_trusted_layer_wins():
    qr = ReceiptData(total=ExtractedField(Decimal("10.00"), QR))
    gemini = ReceiptData(total=ExtractedField(Decimal("10.00"), GEMINI, 0.9))
    result = merge_layers([qr, gemini])
    assert result.data.total is not None
    assert result.data.total.source is QR
    assert result.conflicts == ()


def test_later_layer_fills_missing_fields():
    qr = ReceiptData(total=ExtractedField(Decimal("10.00"), QR))
    docintel = ReceiptData(supplier_name=ExtractedField("Loja", DOCINTEL, 0.95))
    merged = merge_layers([qr, docintel]).data
    assert merged.total is not None
    assert merged.supplier_name is not None
    assert merged.supplier_name.source is DOCINTEL


def test_trusted_value_replaces_doubtful_earlier_one():
    docintel = ReceiptData(supplier_name=ExtractedField("L0ja", DOCINTEL, 0.4))
    gemini = ReceiptData(supplier_name=ExtractedField("Loja", GEMINI, 0.85))
    merged = merge_layers([docintel, gemini]).data
    assert merged.supplier_name == ExtractedField("Loja", GEMINI, 0.85)


def test_most_confident_doubtful_value_is_kept_when_none_is_trusted():
    a = ReceiptData(supplier_name=ExtractedField("A", DOCINTEL, 0.3))
    b = ReceiptData(supplier_name=ExtractedField("B", GEMINI, 0.5))
    merged = merge_layers([a, b]).data
    assert merged.supplier_name is not None
    assert merged.supplier_name.value == "B"


def test_disagreeing_trusted_critical_values_are_conflicts():
    qr = ReceiptData(total=ExtractedField(Decimal("10.00"), QR))
    docintel = ReceiptData(total=ExtractedField(Decimal("100.00"), DOCINTEL, 0.95))
    assert merge_layers([qr, docintel]).conflicts == ("total",)


def test_equivalent_values_are_not_conflicts():
    qr = ReceiptData(
        supplier_nif=ExtractedField("501234560", QR), total=ExtractedField(Decimal("10.00"), QR)
    )
    docintel = ReceiptData(
        supplier_nif=ExtractedField("PT 501234560", DOCINTEL, 0.9),
        total=ExtractedField(Decimal("10.0"), DOCINTEL, 0.9),
    )
    assert merge_layers([qr, docintel]).conflicts == ()


def test_doubtful_disagreement_is_not_a_conflict():
    qr = ReceiptData(total=ExtractedField(Decimal("10.00"), QR))
    gemini = ReceiptData(total=ExtractedField(Decimal("11.00"), GEMINI, 0.5))
    assert merge_layers([qr, gemini]).conflicts == ()


def test_non_critical_disagreement_is_not_a_conflict():
    a = ReceiptData(supplier_name=ExtractedField("Loja A", DOCINTEL, 0.9))
    b = ReceiptData(supplier_name=ExtractedField("Loja B", GEMINI, 0.9))
    assert merge_layers([a, b]).conflicts == ()


def test_empty_data_escalates_required_fields():
    assert fields_to_escalate(ReceiptData()) == ("issue_date", "total", "supplier_nif", "total_vat")


def test_complete_trusted_data_needs_no_escalation():
    data = ReceiptData(
        supplier_nif=ExtractedField("501234560", QR),
        issue_date=ExtractedField(date(2024, 1, 1), QR),
        vat_lines=ExtractedField((VatLine(Decimal(10), Decimal("2.30")),), QR),
        total=ExtractedField(Decimal("12.30"), QR),
    )
    assert fields_to_escalate(data) == ()


def test_doubtful_fields_escalate():
    data = ReceiptData(
        supplier_name=ExtractedField("Loja", DOCINTEL, 0.5),
        issue_date=ExtractedField(date(2024, 1, 1), QR),
        total_vat=ExtractedField(Decimal("2.30"), QR),
        total=ExtractedField(Decimal("12.30"), DOCINTEL, 0.7),
    )
    assert fields_to_escalate(data, threshold=0.8) == ("supplier_name", "total")


def test_disagreeing_dates_are_conflicts():
    qr = ReceiptData(issue_date=ExtractedField(date(2024, 1, 1), QR))
    docintel = ReceiptData(issue_date=ExtractedField(date(2024, 1, 2), DOCINTEL, 0.9))
    assert merge_layers([qr, docintel]).conflicts == ("issue_date",)
