import pytest
from hypothesis import given

from receipt_flow.domain.vat_id import TaxRegime, VatId, canonical_vat, parse_vat_id
from tests.fixtures.synthetic import nifs


@given(nifs())
def test_portuguese_nifs_with_or_without_prefix(nif):
    assert parse_vat_id(nif) == VatId("PT", nif)
    assert parse_vat_id(f"PT {nif}") == VatId("PT", nif)
    assert canonical_vat(f"pt{nif}") == nif


@pytest.mark.parametrize(
    ("raw", "canonical", "regime"),
    [
        ("IE1234567QH", "IE1234567QH", TaxRegime.INTRA_EU),
        ("IE 9S99999L", "IE9S99999L", TaxRegime.INTRA_EU),
        ("NL123456789B01", "NL123456789B01", TaxRegime.INTRA_EU),
        ("DE 123.456.789", "DE123456789", TaxRegime.INTRA_EU),
        ("ESX1234567X", "ESX1234567X", TaxRegime.INTRA_EU),
        ("GR123456789", "EL123456789", TaxRegime.INTRA_EU),
        ("ATU12345678", "ATU12345678", TaxRegime.INTRA_EU),
        ("GB123456789", "GB123456789", TaxRegime.NON_EU),
        ("GB 123 4567 89 012", "GB123456789012", TaxRegime.NON_EU),
        ("CHE123456789MWST", "CHE123456789MWST", TaxRegime.NON_EU),
        ("US12345678901", "US12345678901", TaxRegime.NON_EU),
    ],
)
def test_foreign_ids(raw, canonical, regime):
    parsed = parse_vat_id(raw)
    assert parsed is not None
    assert (parsed.canonical, parsed.regime) == (canonical, regime)


@pytest.mark.parametrize(
    "raw", ["", "123", "501234561", "PT501234561", "IE12", "DE12345678", "NL123456789", "GB12", "X"]
)
def test_invalid_ids(raw):
    assert parse_vat_id(raw) is None
    assert canonical_vat(raw) is None
