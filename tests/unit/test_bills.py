from decimal import Decimal

import pytest

from receipt_flow.domain.models import (
    ExtractedField,
    ExtractionSource,
    ReceiptData,
    SupplyType,
    VatLine,
)
from receipt_flow.errors import ConfigError, ValidationError
from receipt_flow.pipeline.bills import TaxMap, build_lines, implied_rate
from receipt_flow.pipeline.records import PurchaseTax
from tests.fixtures.pipeline import TAXES

QR = ExtractionSource.QR
# Shape of a Portuguese chart: several taxes per rate (domestic + intra-EU goods/services).
PT_CHART = [
    PurchaseTax(5, "23%", Decimal(23)),
    PurchaseTax(13, "23% EU G", Decimal(23)),
    PurchaseTax(14, "23% EU S", Decimal(23)),
    PurchaseTax(6, "13%", Decimal(13)),
    PurchaseTax(22, "22% MA", Decimal(22)),
    PurchaseTax(8, "0%", Decimal(0)),
    PurchaseTax(12, "0% EX", Decimal(0)),
]
MAP = TaxMap.parse("23:5,13:6,22:22,0:8", intra_eu_goods=13, intra_eu_services=14, non_eu=12)


def field(value):
    return ExtractedField(value, QR)


@pytest.mark.parametrize(
    ("line", "tax_id"),
    [
        (VatLine(Decimal(100), Decimal(23)), 5),
        (VatLine(Decimal("10.01"), Decimal("1.30")), 6),  # 12.99% after rounding
        (VatLine(Decimal(100), Decimal(22)), 22),  # Madeira rate maps on its own
        (VatLine(Decimal(100), Decimal(0)), 8),
        (VatLine(Decimal(100), Decimal(0), rate=Decimal(13)), 6),
        (VatLine(Decimal(100), Decimal(21)), None),
        (VatLine(Decimal(0), Decimal(1)), None),
    ],
)
def test_domestic_tax_by_rate(line, tax_id):
    assert MAP.domestic_tax(line) == tax_id


def test_parse_and_configured_ids():
    assert MAP.domestic == {Decimal(23): 5, Decimal(13): 6, Decimal(22): 22, Decimal(0): 8}
    assert MAP.configured_ids == {5, 6, 22, 8, 13, 14, 12}
    assert TaxMap.parse(" ").domestic == {}


@pytest.mark.parametrize("raw", ["23", "23:x", "a:5"])
def test_parse_rejects_malformed_entries(raw):
    with pytest.raises(ConfigError, match="PURCHASE_TAX_MAP"):
        TaxMap.parse(raw)


def test_unambiguous_fallback_skips_rates_with_several_taxes():
    fallback = TaxMap.unambiguous(PT_CHART)
    assert fallback.domestic == {Decimal(13): 6, Decimal(22): 22}
    assert TaxMap.unambiguous(TAXES).domestic == {t.rate: t.tax_id for t in TAXES}


def test_implied_rate_of_zero_base_is_unknown():
    assert implied_rate(VatLine(Decimal(0), Decimal(1))) is None


def test_domestic_lines_with_stamp_duty_untaxed():
    data = ReceiptData(
        supplier_nif=field("501234560"),
        vat_lines=field(
            (
                VatLine(Decimal(100), Decimal(23), category="PT:normal"),
                VatLine(Decimal(0), Decimal("0.40"), category="stamp_duty"),
            )
        ),
    )
    lines = build_lines(data, MAP)
    assert [(line.description, line.amount, line.tax_ids) for line in lines] == [
        ("Compra (PT:normal)", Decimal("100.00"), (5,)),
        ("Compra (stamp_duty)", Decimal("0.40"), ()),
    ]


def test_single_domestic_line_from_totals():
    data = ReceiptData(total=field(Decimal("12.30")), total_vat=field(Decimal("2.30")))
    (line,) = build_lines(data, MAP)
    assert (line.description, line.amount, line.tax_ids) == ("Compra", Decimal("10.00"), (5,))


def test_unknown_domestic_rate_fails():
    data = ReceiptData(vat_lines=field((VatLine(Decimal(100), Decimal(21)),)))
    with pytest.raises(ValidationError, match="no purchase tax"):
        build_lines(data, MAP)


def test_untaxed_line_without_zero_tax_has_no_taxes():
    data = ReceiptData(vat_lines=field((VatLine(Decimal(5), Decimal(0)),)))
    (line,) = build_lines(data, TaxMap.parse("23:5"))
    assert line.tax_ids == ()


def test_missing_amounts_fail():
    with pytest.raises(ValidationError, match="cannot build"):
        build_lines(ReceiptData(total=field(Decimal(1))), MAP)


@pytest.mark.parametrize(
    ("supply", "default", "tax", "label"),
    [
        (SupplyType.SERVICES, SupplyType.GOODS, 14, "serviços"),
        (SupplyType.GOODS, SupplyType.SERVICES, 13, "bens"),
        (None, SupplyType.SERVICES, 14, "serviços"),
        (None, SupplyType.GOODS, 13, "bens"),
    ],
)
def test_intra_eu_reverse_charge(supply, default, tax, label):
    data = ReceiptData(
        supplier_nif=field("IE1234567QH"),
        total=field(Decimal("45.90")),
        supply_type=None if supply is None else field(supply),
    )
    (line,) = build_lines(data, MAP, default)
    assert (line.description, line.amount, line.tax_ids) == (
        f"Compra intracomunitária ({label})", Decimal("45.90"), (tax,),
    )  # fmt: skip


def test_non_eu_purchase():
    data = ReceiptData(supplier_nif=field("GB123456789"), total=field(Decimal("80")))
    (line,) = build_lines(data, MAP)
    assert (line.description, line.amount, line.tax_ids) == (
        "Compra fora da UE",
        Decimal("80.00"),
        (12,),
    )


def test_foreign_without_configured_tax_or_total_fails():
    gb = ReceiptData(supplier_nif=field("GB123456789"), total=field(Decimal("80")))
    with pytest.raises(ValidationError, match="no purchase tax configured"):
        build_lines(gb, TaxMap.parse("23:5"))
    with pytest.raises(ValidationError, match="without a total"):
        build_lines(ReceiptData(supplier_nif=field("GB123456789")), MAP)
