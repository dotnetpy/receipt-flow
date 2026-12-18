import io
from datetime import UTC, date, datetime

import httpx
import pytest

from receipt_flow.adapters.fakes import FakeDocumentAnalyzer, FakeLlm, FakeQrDecoder
from receipt_flow.config import Settings
from receipt_flow.errors import ConfigError
from receipt_flow.extraction.cascade import ExtractionCascade
from receipt_flow.rehearsal import rehearse
from tests.fixtures.pipeline import BUYER_NIF, CHAT_ID, ERRORS_CHAT_ID, SUPPLIER_NIF
from tests.fixtures.synthetic import SyntheticInvoice

QR_FILE = SyntheticInvoice(SUPPLIER_NIF, BUYER_NIF, date(2024, 6, 1)).qr_payload().encode()
SENT_AT = int(datetime(2024, 6, 10, 10, tzinfo=UTC).timestamp())


class FakeBot:
    def __init__(self, updates):
        self.updates = updates
        self.sent = 0

    def get_updates(self):
        return self.updates

    def download_file(self, file_id):
        assert file_id == "qr"
        return QR_FILE

    def send_message(self, *args, **kwargs):  # pragma: no cover - must never be called
        self.sent += 1
        raise AssertionError

    send_document = send_message


def update(update_id, message_id, chat_id=CHAT_ID, **message):
    return {
        "update_id": update_id,
        "message": {
            "message_id": message_id,
            "date": SENT_AT,
            "chat": {"id": chat_id, "type": "supergroup"},
            "from": {"id": 7, "is_bot": False, "first_name": "x"},
            **message,
        },
    }


def settings(**changes):
    values = {
        "telegram_bot_token": "t", "telegram_invoices_chat_id": CHAT_ID,
        "telegram_errors_chat_id": ERRORS_CHAT_ID, "docintel_endpoint": "https://d.invalid",
        "docintel_key": "k", "gemini_api_key": "g", "gemini_model": "m",
    } | changes  # fmt: skip
    return Settings.model_validate(values)


def cascade():
    return ExtractionCascade(FakeQrDecoder(), FakeDocumentAnalyzer(), FakeLlm(), threshold=0.8)


def test_rehearsal_never_replies_or_writes_and_prints_the_outcome():
    bot = FakeBot([
        update(1, 10, photo=[{"file_id": "qr", "file_unique_id": "u", "width": 1, "height": 1}]),
        update(2, 11, text="olá"),
        update(3, 12, chat_id=-1, text="other chat"),
    ])  # fmt: skip
    out = io.StringIO()
    code = rehearse(
        settings(), httpx.Client(), out, cascade=cascade(), bot=bot,
        clock=lambda: datetime(2024, 6, 30, 20, tzinfo=UTC),
    )  # fmt: skip
    text = out.getvalue()
    assert code == 0
    assert bot.sent == 0
    assert "mensagens do grupo de faturas: 2" in text
    assert "lançaria=1" in text
    assert "fatura (não criada)" in text
    assert "responderia em [erros]" in text
    assert SUPPLIER_NIF not in text
    assert "assumidos como existentes" in text


def test_empty_group():
    out = io.StringIO()
    bot = FakeBot([])
    assert rehearse(settings(), httpx.Client(), out, cascade=cascade(), bot=bot) == 0
    assert "mensagens do grupo de faturas: 0" in out.getvalue()


def test_missing_settings():
    with pytest.raises(ConfigError, match="GEMINI_MODEL"):
        rehearse(settings(gemini_model=""), httpx.Client(), io.StringIO(), bot=FakeBot([]))
