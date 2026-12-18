from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from receipt_flow.adapters.fakes import FakePartner
from receipt_flow.domain.models import (
    ErrorReason,
    ErrorStatus,
    ExtractedField,
    ExtractionSource,
    ReceiptData,
    SupplyType,
    VatLine,
)
from receipt_flow.errors import ConfigError
from receipt_flow.pipeline.bills import TaxMap
from receipt_flow.pipeline.notifications import ERROR_MESSAGES
from receipt_flow.pipeline.processor import TAG_REVIEW_SUPPLY, ProcessorConfig
from receipt_flow.pipeline.records import PurchaseTax
from tests.fixtures.pipeline import BUYER_NIF, CHAT_ID, ERRORS_CHAT_ID, Harness, message

DOCINTEL = ExtractionSource.DOCINTEL
PHOTO = b"\xff\xd8 foreign invoice"
GB_VAT, IE_VAT = "GB123456789", "IE1234567QH"
CHART = [
    PurchaseTax(5, "23%", Decimal(23)),
    PurchaseTax(13, "23% EU G", Decimal(23)),
    PurchaseTax(14, "23% EU S", Decimal(23)),
    PurchaseTax(8, "0%", Decimal(0)),
    PurchaseTax(12, "0% EX", Decimal(0)),
]
MAP = TaxMap.parse("23:5,0:8", intra_eu_goods=13, intra_eu_services=14, non_eu=12)


def f(value):
    return ExtractedField(value, DOCINTEL, 0.95)


def invoice(vat_id: str, currency: str, total: str, vat: str = "0", **changes) -> ReceiptData:
    base = ReceiptData(
        supplier_nif=f(vat_id),
        supplier_name=f("Foreign Supplier Ltd"),
        buyer_nif=f(BUYER_NIF),
        document_number=f("INV-001"),
        issue_date=f(date(2024, 6, 20)),
        total=f(Decimal(total)),
        total_vat=f(Decimal(vat)),
        currency=f(currency),
    )
    return replace(base, **changes)


def harness(data: ReceiptData) -> Harness:
    h = Harness()
    h.accounting.taxes = list(CHART)
    h.accounting.partners = []
    h.config = ProcessorConfig(
        errors_chat_id=ERRORS_CHAT_ID, tax_map=MAP, invoices_group_replies=True
    )
    h.add_file("p", PHOTO)
    h.analyzer.results[PHOTO] = data
    return h


def photo(message_id=1, text="", **kwargs):
    return message(message_id, file_id="p", mime_type="image/jpeg", text=text, **kwargs)


def error_for(h, message_id):
    error = h.errors.find_by_message(CHAT_ID, message_id)
    assert error is not None
    return error


def test_pounds_invoice_asks_for_the_euro_amount():
    h = harness(invoice(GB_VAT, "GBP", "45.00"))
    h.add(photo())
    h.processor().run()
    error = error_for(h, 1)
    assert (error.reason, error.detail) == (ErrorReason.FOREIGN_CURRENCY, "foreign_currency")
    assert "valor efetivamente pago em euros" in h.replies()[0]
    assert h.accounting.bills == {}


def test_reply_with_euros_books_the_paid_amount_outside_eu():
    h = harness(invoice(GB_VAT, "GBP", "45.00"))
    h.add(photo())
    h.processor().run()

    h.add(message(2, text="pago 52,30€", minutes=60, reply_to=1))
    h.processor().run()

    assert error_for(h, 1).status is ErrorStatus.RESOLVED
    (bill,) = h.accounting.bills.values()
    assert [(line.amount, line.tax_ids) for line in bill.lines] == [(Decimal("52.30"), (12,))]
    assert "Valor pago em EUR indicado no Telegram (fatura em GBP)" in bill.tags
    (partner,) = h.accounting.partners
    assert partner.nif == GB_VAT


def test_caption_with_euros_books_directly():
    h = harness(invoice(GB_VAT, "GBP", "45.00"))
    h.add(photo(text="pago 52,30 €"))
    assert h.processor().run().posted == 1


def test_intra_eu_reverse_charge_goods_by_default_tagged_for_review():
    h = harness(invoice(IE_VAT, "EUR", "99.00"))
    h.add(photo())
    h.processor().run()
    (bill,) = h.accounting.bills.values()
    assert [(line.description, line.tax_ids) for line in bill.lines] == [
        ("Compra intracomunitária (bens)", (13,))
    ]
    assert TAG_REVIEW_SUPPLY in bill.tags


def test_intra_eu_services_when_classified():
    h = harness(invoice(IE_VAT, "EUR", "99.00", supply_type=f(SupplyType.SERVICES)))
    h.add(photo())
    h.processor().run()
    (bill,) = h.accounting.bills.values()
    assert bill.lines[0].tax_ids == (14,)
    assert TAG_REVIEW_SUPPLY not in bill.tags


def test_known_foreign_supplier_is_reused():
    h = harness(invoice(IE_VAT, "EUR", "99.00"))
    h.accounting.partners = [FakePartner(77, IE_VAT, "Known Ltd")]
    h.add(photo())
    h.processor().run()
    (bill,) = h.accounting.bills.values()
    assert bill.partner_id == 77


@pytest.mark.parametrize("vat_id", [IE_VAT, GB_VAT])
def test_foreign_vat_charged_goes_to_manual_booking(vat_id):
    h = harness(invoice(vat_id, "EUR", "123.00", vat="23.00"))
    h.add(photo())
    h.processor().run()
    assert error_for(h, 1).reason is ErrorReason.FOREIGN_VAT_CHARGED
    assert h.replies() == [ERROR_MESSAGES[ErrorReason.FOREIGN_VAT_CHARGED]]


def test_foreign_vat_charged_is_still_caught_after_a_euro_reply():
    h = harness(invoice(GB_VAT, "GBP", "54.00", vat="9.00"))
    h.add(photo(text="pago 63€"))
    h.processor().run()
    assert error_for(h, 1).reason is ErrorReason.FOREIGN_VAT_CHARGED


def test_invalid_foreign_vat_id_is_reported():
    h = harness(invoice("DE123", "EUR", "10.00"))
    h.add(photo())
    h.processor().run()
    assert error_for(h, 1).reason is ErrorReason.INVALID_SUPPLIER_NIF


def test_tax_map_must_reference_odoo_purchase_taxes():
    h = harness(invoice(IE_VAT, "EUR", "1.00"))
    h.config = ProcessorConfig(errors_chat_id=ERRORS_CHAT_ID, tax_map=TaxMap.parse("23:999"))
    with pytest.raises(ConfigError, match="999"):
        h.processor().run()


def test_ambiguous_rate_without_map_is_never_guessed():
    domestic = ReceiptData(
        supplier_nif=f("501234560"),
        buyer_nif=f(BUYER_NIF),
        issue_date=f(date(2024, 6, 20)),
        vat_lines=f((VatLine(Decimal(100), Decimal(23)),)),
        total=f(Decimal(123)),
    )
    h = harness(domestic)
    h.accounting.partners = [FakePartner(500, "501234560", "PT supplier")]
    h.config = ProcessorConfig(errors_chat_id=ERRORS_CHAT_ID)  # no map: 23% is ambiguous
    h.add(photo())
    h.processor().run()
    assert error_for(h, 1).reason is ErrorReason.UNKNOWN_VAT_RATE
