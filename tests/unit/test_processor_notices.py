"""Default notifications: the invoices group stays silent, the errors group gets it all."""

import json
from dataclasses import replace
from decimal import Decimal

from receipt_flow.domain.models import ErrorStatus, ExtractedField, ExtractionSource, ReceiptData
from receipt_flow.pipeline.notifications import to_plain_text
from receipt_flow.pipeline.processor import ProcessorConfig
from tests.fixtures.pipeline import CHAT_ID, ERRORS_CHAT_ID, SUPPLIER_NIF, Harness, message
from tests.unit.test_processor import QR_FILE

DOCINTEL = ExtractionSource.DOCINTEL
PHOTO = b"\xff\xd8 no total"
RAW = json.dumps({"message": {"from": {"id": 1001, "first_name": "Ana", "last_name": "Silva"}}})


def harness() -> Harness:
    h = Harness()
    h.config = ProcessorConfig(errors_chat_id=ERRORS_CHAT_ID)
    return h


def photo(message_id, file_id, minutes=0):
    item = message(message_id, file_id=file_id, mime_type="image/jpeg", minutes=minutes)
    return replace(item, raw_update=RAW)


def errors_group(h):
    return [
        to_plain_text(m.text)
        for m in h.messenger.sent
        if m.chat_id == ERRORS_CHAT_ID and m.filename is None
    ]


def invoices_group(h):
    return [m.text for m in h.messenger.sent if m.chat_id == CHAT_ID]


def test_error_goes_only_to_the_errors_group_with_sender_and_next_step():
    h = harness()
    h.add_file("bad", PHOTO)
    h.analyzer.results[PHOTO] = ReceiptData(
        supplier_nif=ExtractedField(SUPPLIER_NIF, DOCINTEL, 0.95)
    )
    h.add(photo(1, "bad"))
    h.processor().run()

    assert invoices_group(h) == []
    (alert,) = [t for t in errors_group(h) if t.startswith("🚨")]
    assert "Enviada por: Ana Silva" in alert
    assert "envie-a no grupo de faturas" in alert
    assert SUPPLIER_NIF not in alert


def test_resubmission_resolves_and_is_announced():
    h = harness()
    h.add_file("bad", PHOTO)
    h.analyzer.results[PHOTO] = ReceiptData(
        supplier_nif=ExtractedField(SUPPLIER_NIF, DOCINTEL, 0.95),
        total=ExtractedField(Decimal("12.30"), DOCINTEL, 0.95),
    )
    h.add(photo(1, "bad"))
    h.processor().run()

    h.add_file("qr", QR_FILE)
    h.add(photo(2, "qr", minutes=60))
    h.processor().run()

    assert len(h.accounting.bills) == 1
    error = h.errors.find_by_message(CHAT_ID, 1)
    assert error is not None
    assert error.status is ErrorStatus.PROBABLY_RESOLVED
    assert any("provavelmente resolvido" in t for t in errors_group(h))
    assert invoices_group(h) == []


def test_duplicate_is_reported_in_the_errors_group_only():
    h = harness()
    h.add_file("qr", QR_FILE)
    h.add(photo(1, "qr"), photo(2, "qr", minutes=30))
    h.processor().run()
    assert invoices_group(h) == []
    assert any(t.startswith("ℹ️ INFO · Fatura duplicada ignorada") for t in errors_group(h))  # noqa: RUF001
    assert not any(t.startswith("🚨") for t in errors_group(h))


def test_error_alert_carries_a_copy_of_the_document():
    h = Harness()
    h.add_file("p", b"not an invoice")
    h.add(message(1, file_id="p", mime_type="image/jpeg"))
    h.processor().run()
    copies = [m for m in h.messenger.sent if m.copied_from == 1]
    assert len(copies) == 1
    assert copies[0].chat_id == ERRORS_CHAT_ID
    assert "ERRO" in copies[0].text


def test_with_group_replies_the_alert_links_to_the_bot_reply():
    h = Harness()
    h.config = replace(h.config, invoices_group_replies=True)
    h.add_file("p", b"not an invoice")
    h.add(message(1, file_id="p", mime_type="image/jpeg"))
    h.processor().run()
    reply = next(m for m in h.messenger.sent if m.chat_id == CHAT_ID)
    assert reply.reply_to == 1
    alert = next(m for m in h.messenger.sent if m.copied_from == 1)
    assert f"/{reply.message_id}" in alert.text
