from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from receipt_flow.adapters.fakes import FakePartner
from receipt_flow.domain.models import (
    ErrorReason,
    ErrorStatus,
    ExtractedField,
    ExtractionSource,
    MessageStatus,
    ReceiptData,
    VatLine,
)
from receipt_flow.domain.policies import (
    MissingBuyerNifPolicy,
    ProcessingPolicies,
    TextOnlyPolicy,
)
from receipt_flow.errors import OdooError, TransientError
from receipt_flow.pipeline.notifications import ERROR_MESSAGES
from receipt_flow.pipeline.processor import ProcessorConfig
from tests.fixtures.pipeline import (
    BUYER_NIF,
    CHAT_ID,
    ERRORS_CHAT_ID,
    SUPPLIER_NIF,
    Harness,
    message,
)
from tests.fixtures.synthetic import SyntheticInvoice

INVOICE = SyntheticInvoice(SUPPLIER_NIF, BUYER_NIF, date(2024, 6, 1))
QR_FILE = INVOICE.qr_payload().encode()
PHOTO = b"\xff\xd8 photo without qr"
DOCINTEL = ExtractionSource.DOCINTEL


def photo(message_id: int = 1, file_id: str = "qr", **kwargs):
    return message(message_id, file_id=file_id, mime_type="image/jpeg", **kwargs)


def ocr(confidence: float = 0.95, **changes) -> ReceiptData:
    base = ReceiptData(
        supplier_nif=ExtractedField(SUPPLIER_NIF, DOCINTEL, confidence),
        buyer_nif=ExtractedField(BUYER_NIF, DOCINTEL, confidence),
        issue_date=ExtractedField(date(2024, 6, 1), DOCINTEL, confidence),
        vat_lines=ExtractedField((VatLine(Decimal(10), Decimal("2.30")),), DOCINTEL, confidence),
        total=ExtractedField(Decimal("12.30"), DOCINTEL, confidence),
    )
    return replace(base, **changes)


def error_for(h: Harness, message_id: int):
    error = h.errors.find_by_message(CHAT_ID, message_id)
    assert error is not None
    return error


def test_qr_invoice_is_posted_as_draft_with_attachment():
    h = Harness()
    h.add_file("qr", QR_FILE)
    h.add(photo(text="obra A"))

    summary = h.processor().run()

    assert (summary.posted, summary.errors, summary.by_source) == (1, 0, {"qr": 1})
    (bill,) = h.accounting.bills.values()
    assert (bill.partner_id, bill.reference, bill.invoice_date) == (500, "FT A/1", date(2024, 6, 1))
    assert [(line.amount, line.tax_ids) for line in bill.lines] == [(Decimal("10.00"), (3,))]
    assert bill.attachment == QR_FILE
    assert bill.attachment_name == "telegram-1.jpg"
    assert "Telegram (https://t.me/c/1234567890/1)" in bill.note
    assert bill.tags == ("Criado via Telegram",)
    assert f"raw/{CHAT_ID}/1/telegram-1.jpg" in h.files.items
    assert h.messages.items[f"{CHAT_ID}:1"].status is MessageStatus.POSTED
    assert h.replies() == []
    assert h.runs.items == [summary]


def test_daily_report_is_sent_and_stored_even_without_errors():
    h = Harness()
    h.processor().run()
    sent = [m for m in h.messenger.sent if m.chat_id == ERRORS_CHAT_ID]
    assert "RELATÓRIO DIÁRIO" in sent[0].text
    assert sent[1].filename == "relatorio-2024-06-30.xlsx"
    assert "reports/relatorio-2024-06-30.xlsx" in h.files.items


def test_rerun_is_idempotent_and_resent_file_is_duplicate():
    h = Harness()
    h.add_file("qr", QR_FILE)
    h.add(photo())
    h.processor().run()
    assert h.processor().run().groups == 0

    h.add(photo(2, minutes=30))
    summary = h.processor().run()

    assert (summary.posted, summary.errors, summary.ignored) == (0, 0, 1)
    assert len(h.accounting.bills) == 1
    duplicate = error_for(h, 2)
    assert (duplicate.reason, duplicate.status) == (ErrorReason.DUPLICATE, ErrorStatus.IGNORED)
    assert h.messages.items[f"{CHAT_ID}:2"].status is MessageStatus.IGNORED
    assert h.replies() == [ERROR_MESSAGES[ErrorReason.DUPLICATE]]


def test_bill_already_in_odoo_is_duplicate():
    h = Harness()
    h.add_file("qr", QR_FILE)
    h.add(photo())
    h.processor().run()
    h.posted.items.clear()
    h.add_file("copy", QR_FILE + b" ")
    h.add(photo(2, file_id="copy", minutes=30))

    h.processor().run()

    assert error_for(h, 2).reason is ErrorReason.DUPLICATE


def test_data_error_replies_to_the_document_and_opens_an_error():
    h = Harness()
    h.add_file("p", PHOTO)
    h.analyzer.results[PHOTO] = ocr(total=None)
    h.add(photo(file_id="p"))

    summary = h.processor().run()

    assert summary.errors == 1
    error = error_for(h, 1)
    assert (error.reason, error.status, error.supplier_nif) == (
        ErrorReason.MISSING_TOTAL, ErrorStatus.OPEN, SUPPLIER_NIF,
    )  # fmt: skip
    reply = h.messenger.sent[0]
    assert (reply.chat_id, reply.reply_to) == (CHAT_ID, 1)
    assert error.notification_message_id == reply.message_id
    assert h.messages.items[f"{CHAT_ID}:1"].status is MessageStatus.ERROR
    assert h.llm.calls  # escalated before giving up


def test_reply_with_correction_resolves_the_error():
    h = Harness()
    h.add_file("p", PHOTO)
    h.analyzer.results[PHOTO] = ocr(total=None)
    h.add(photo(file_id="p"))
    h.processor().run()
    notification = error_for(h, 1).notification_message_id

    h.add(message(2, text="total 12,30€", minutes=60, reply_to=notification))
    h.now += timedelta(days=1)  # the daily report goes out once per day
    summary = h.processor().run()

    assert summary.posted == 1
    assert error_for(h, 1).status is ErrorStatus.RESOLVED
    assert "Resolvidos hoje: 1" in h.messenger.sent[-2].text


def test_daily_report_is_sent_once_per_day():
    h = Harness()
    h.processor().run()
    h.processor().run()
    h.processor().run(send_report=False)
    reports = [m for m in h.messenger.sent if m.chat_id == ERRORS_CHAT_ID and m.filename is None]
    assert len(reports) == 1
    assert h.runs.items[0].report_date is not None
    assert h.runs.items[1].report_date is None
    h.now += timedelta(days=1)
    h.processor().run()
    assert len([m for m in h.messenger.sent if m.filename]) == 2


def test_correction_overrides_conflicting_values():
    h = Harness()
    h.add_file("qr", QR_FILE)
    h.analyzer.results[QR_FILE] = ocr(total=ExtractedField(Decimal(99), DOCINTEL, 0.95))
    h.config = ProcessorConfig(
        errors_chat_id=ERRORS_CHAT_ID,
        policies=ProcessingPolicies(missing_buyer_nif=MissingBuyerNifPolicy.REPORT),
    )
    h.accounting.partners.clear()  # unknown supplier: docintel runs for the name
    h.analyzer.results[QR_FILE] = replace(
        h.analyzer.results[QR_FILE], supplier_name=ExtractedField("Loja", DOCINTEL, 0.95)
    )
    h.add(photo())
    h.processor().run()
    assert error_for(h, 1).reason is ErrorReason.CONFLICTING_VALUES

    h.add(message(2, text=f"o total é {INVOICE.total:.2f}€", minutes=60, reply_to=1))
    h.processor().run()

    assert error_for(h, 1).status is ErrorStatus.RESOLVED


def test_failed_correction_reopens_and_replies_to_the_correction():
    h = Harness()
    h.add_file("p", PHOTO)
    h.analyzer.results[PHOTO] = ocr(total=None)
    h.add(photo(file_id="p"))
    h.processor().run()

    h.add(message(2, text="não sei o total", minutes=60, reply_to=1))
    h.processor().run()

    error = error_for(h, 1)
    assert (error.status, error.message_ids) == (ErrorStatus.OPEN, (1, 2))
    replies = [m for m in h.messenger.sent if m.chat_id == CHAT_ID]
    assert replies[-1].reply_to == 2


def test_reply_to_a_normal_message_is_processed_on_its_own():
    h = Harness()
    h.add(message(5, text="bom dia", reply_to=1))
    assert h.processor().run().ignored == 1


def test_unknown_supplier_is_created_with_name_from_docintel():
    h = Harness()
    h.accounting.partners.clear()
    h.add_file("qr", QR_FILE)
    h.analyzer.results[QR_FILE] = ReceiptData(
        supplier_name=ExtractedField("Materiais Exemplo", DOCINTEL, 0.95)
    )
    h.add(photo())

    summary = h.processor().run()

    assert summary.posted == 1
    (partner,) = h.accounting.partners
    assert (partner.nif, partner.name) == (SUPPLIER_NIF, "Materiais Exemplo")


def test_unknown_supplier_without_name_is_an_error():
    h = Harness()
    h.accounting.partners.clear()
    h.add_file("qr", QR_FILE)
    h.add(photo())
    h.processor().run()
    assert error_for(h, 1).reason is ErrorReason.MISSING_SUPPLIER


def test_supplier_found_by_name_only():
    h = Harness()
    h.accounting.partners = [FakePartner(7, None, "Loja Sem NIF")]
    h.add_file("p", PHOTO)
    h.analyzer.results[PHOTO] = ocr(
        supplier_nif=None, supplier_name=ExtractedField("Loja Sem NIF", DOCINTEL, 0.95)
    )
    h.add(photo(file_id="p"))
    h.processor().run()
    (bill,) = h.accounting.bills.values()
    assert (bill.partner_id, bill.reference) == (7, "TG-1")


def test_name_without_valid_nif_and_unknown_is_an_error():
    h = Harness()
    h.accounting.partners.clear()
    h.add_file("p", PHOTO)
    h.analyzer.results[PHOTO] = ocr(
        supplier_nif=None, supplier_name=ExtractedField("Desconhecida", DOCINTEL, 0.95)
    )
    h.add(photo(file_id="p"))
    h.processor().run()
    assert error_for(h, 1).reason is ErrorReason.MISSING_SUPPLIER


def test_gemini_quota_defers_without_error():
    h = Harness()
    h.add_file("p", PHOTO)
    h.llm.quota_exhausted = True
    h.add(photo(file_id="p"))

    summary = h.processor().run()

    assert (summary.deferred, summary.errors) == (1, 0)
    assert h.messages.items[f"{CHAT_ID}:1"].status is MessageStatus.PENDING
    assert h.replies() == []


def test_transient_failures_retry_then_become_errors():
    h = Harness()
    h.add_file("qr", QR_FILE)
    h.accounting.fail_with = lambda: TransientError("odoo down")
    h.add(photo())

    for attempt in (1, 2, 3):
        h.processor().run()
        stored = h.messages.items[f"{CHAT_ID}:1"]
        assert (stored.status, stored.attempts) == (MessageStatus.RETRY, attempt)
    h.processor().run()

    assert error_for(h, 1).reason is ErrorReason.PROCESSING_FAILED


def test_odoo_rejection_is_reported():
    h = Harness()
    h.add_file("qr", QR_FILE)
    h.accounting.fail_with = lambda: OdooError("access denied")
    h.add(photo())
    h.processor().run()
    error = error_for(h, 1)
    assert (error.reason, error.detail) == (ErrorReason.PROCESSING_FAILED, "OdooError")


def test_rate_without_odoo_tax_is_reported():
    h = Harness()
    h.add_file("p", PHOTO)
    h.analyzer.results[PHOTO] = ocr(
        vat_lines=ExtractedField((VatLine(Decimal(10), Decimal("2.10")),), DOCINTEL, 0.95),
        total=ExtractedField(Decimal("12.10"), DOCINTEL, 0.95),
    )
    h.add(photo(file_id="p"))
    h.processor().run()
    assert error_for(h, 1).reason is ErrorReason.UNKNOWN_VAT_RATE


def test_unreadable_document():
    h = Harness()
    h.add_file("p", PHOTO)
    h.add(photo(file_id="p"))
    h.processor().run()
    assert error_for(h, 1).reason is ErrorReason.UNREADABLE


def test_irrelevant_messages_are_ignored_silently():
    h = Harness()
    h.add(message(1, text="bom dia"))
    summary = h.processor().run()
    assert summary.ignored == 1
    assert h.messages.items[f"{CHAT_ID}:1"].status is MessageStatus.IGNORED
    assert h.replies() == []


def test_text_only_purchase_is_reported_by_default():
    h = Harness()
    h.add(message(1, text=f"areia, Loja, 12,30€, NIF {SUPPLIER_NIF}"))
    h.processor().run()
    assert error_for(h, 1).reason is ErrorReason.TEXT_ONLY
    assert h.llm.calls == []


def test_text_only_purchase_posts_tagged_draft_when_allowed():
    h = Harness()
    h.config = ProcessorConfig(
        errors_chat_id=ERRORS_CHAT_ID,
        policies=ProcessingPolicies(
            text_only=TextOnlyPolicy.DRAFT_TAGGED,
            missing_buyer_nif=MissingBuyerNifPolicy.DRAFT_TAGGED,
        ),
    )
    text = f"areia, Loja, 12,30€, NIF {SUPPLIER_NIF}"
    h.llm.texts[text] = ReceiptData(
        total_vat=ExtractedField(Decimal("2.30"), ExtractionSource.GEMINI, 0.9)
    )
    h.add(message(1, text=text))

    summary = h.processor().run()

    assert summary.by_source == {"gemini": 1}
    (bill,) = h.accounting.bills.values()
    assert bill.tags == ("Criado via Telegram", "Sem documento", "Sem NIF do adquirente")
    assert bill.attachment is None


def test_new_bill_marks_similar_open_error_probably_resolved():
    h = Harness()
    h.add_file("p", PHOTO)
    h.analyzer.results[PHOTO] = ocr(
        issue_date=None, total=ExtractedField(INVOICE.total, DOCINTEL, 0.95)
    )
    h.add(photo(file_id="p"))
    h.processor().run()
    assert error_for(h, 1).status is ErrorStatus.OPEN

    h.add_file("qr", QR_FILE)
    h.add(photo(2, minutes=120))
    h.processor().run()

    assert error_for(h, 1).status is ErrorStatus.PROBABLY_RESOLVED


def test_other_senders_errors_are_left_alone():
    h = Harness()
    h.add_file("p", PHOTO)
    h.analyzer.results[PHOTO] = ocr(
        issue_date=None, total=ExtractedField(INVOICE.total, DOCINTEL, 0.95)
    )
    h.add(photo(file_id="p", sender=77))
    h.processor().run()
    h.add_file("qr", QR_FILE)
    h.add(photo(2, minutes=120))
    h.processor().run()
    assert error_for(h, 1).status is ErrorStatus.OPEN


def test_notification_failures_do_not_lose_the_error():
    h = Harness()
    h.add_file("p", PHOTO)

    def broken(*_args, **_kwargs) -> int:
        raise TransientError("telegram down")

    h.messenger.send_message = broken  # type: ignore[method-assign]
    h.add(photo(file_id="p"))
    h.processor().run()
    assert error_for(h, 1).notification_message_id is None


def test_recent_group_waits_for_the_next_run():
    h = Harness()
    h.add_file("q", QR_FILE)
    h.add(photo(file_id="q"))
    h.now = next(iter(h.messages.items.values())).sent_at + timedelta(minutes=2)
    assert h.processor().run().groups == 0
    h.now += timedelta(minutes=10)
    assert h.processor().run().posted == 1


def test_report_waits_for_the_configured_hour():
    h = Harness()
    h.config = replace(h.config, daily_report_hour=21)  # Lisbon is UTC+1 in June
    h.now = h.now.replace(hour=12)
    h.processor().run()
    assert not [m for m in h.messenger.sent if m.filename]
    h.now = h.now.replace(hour=20, minute=30)
    h.processor().run()
    assert len([m for m in h.messenger.sent if m.filename]) == 1


def test_runs_outside_processing_hours_do_nothing():
    h = Harness()
    h.config = replace(h.config, local_tz=ZoneInfo("Europe/Rome"), processing_hours=(8, 20))
    h.add_file("q", QR_FILE)
    h.add(photo(file_id="q"))
    h.now = h.now.replace(hour=21)  # 23:00 in Milan (summer)
    assert h.processor().run().groups == 0
    assert h.messenger.sent == []
    h.now = h.now.replace(hour=17)  # 19:00 in Milan
    assert h.processor().run().posted == 1


def test_report_hour_and_alert_times_use_the_team_timezone():
    h = Harness()
    h.config = replace(h.config, local_tz=ZoneInfo("Europe/Rome"), daily_report_hour=20)
    h.now = h.now.replace(hour=17, minute=30)  # 19:30 in Milan
    h.processor().run()
    assert not [m for m in h.messenger.sent if m.filename]
    h.now = h.now.replace(hour=18, minute=0)  # 20:00 in Milan
    h.processor().run()
    assert len([m for m in h.messenger.sent if m.filename]) == 1


def test_unsupported_file_gets_a_visible_notice():
    h = Harness()
    h.add(
        message(
            1,
            file_id="x",
            mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    )
    summary = h.processor().run()
    assert summary.ignored == 1
    assert h.messages.items[f"{CHAT_ID}:1"].status is MessageStatus.IGNORED
    notices = [m.text for m in h.messenger.sent if m.chat_id == ERRORS_CHAT_ID and not m.filename]
    assert any("Ficheiro ignorado" in t for t in notices)


def test_quota_wait_is_capped_and_becomes_an_error():
    h = Harness()
    h.add_file("p", PHOTO)
    h.llm.quota_exhausted = True
    h.add(photo(file_id="p"))
    h.processor().run()
    assert h.messages.items[f"{CHAT_ID}:1"].status is MessageStatus.PENDING
    h.now += timedelta(hours=25)
    summary = h.processor().run()
    assert summary.errors == 1
    assert error_for(h, 1).reason is ErrorReason.PROCESSING_FAILED


def test_report_reconciles_every_message_received_today():
    h = Harness()
    h.add_file("q", QR_FILE)
    h.add(photo(file_id="q"))
    h.add(message(2, text="bom dia", minutes=30))
    h.processor().run()
    report = next(m.text for m in h.messenger.sent if "RELATÓRIO" in m.text)
    assert "Mensagens recebidas hoje: 2" in report
    assert "lançadas: 1" in report
    assert "ignoradas: 1" in report
    assert "Todas as mensagens recebidas foram verificadas" in report
