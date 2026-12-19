import importlib.util
import json
from datetime import UTC, datetime
from http import HTTPStatus
from pathlib import Path

import azure.functions as func
import pytest

from receipt_flow.adapters.fakes import FakeMessageStore
from receipt_flow.domain.models import MessageStatus
from receipt_flow.errors import TransientError
from receipt_flow.pipeline.records import RunSummary
from receipt_flow.pipeline.webhook import handle_update

CHAT = -1001234567890
SECRET = "s3cret"  # noqa: S105 - test value
UPDATE = {
    "update_id": 1,
    "message": {
        "message_id": 7,
        "date": 1717236000,
        "chat": {"id": CHAT},
        "from": {"id": 42},
        "text": "areia 5€",
    },
}


def handle(body, header=SECRET, store=None):
    return handle_update(
        body if isinstance(body, bytes) else json.dumps(body).encode(),
        header,
        expected_secret=SECRET,
        invoices_chat_id=CHAT,
        store=store or FakeMessageStore(),
    )


def test_stores_new_update_once():
    store = FakeMessageStore()
    assert handle(UPDATE, store=store) is HTTPStatus.OK
    assert handle(UPDATE, store=store) is HTTPStatus.OK
    (message,) = store.items.values()
    assert (message.status, message.text) == (MessageStatus.PENDING, "areia 5€")


@pytest.mark.parametrize("header", [None, "", "wrong"])
def test_rejects_bad_secret(header):
    store = FakeMessageStore()
    assert handle(UPDATE, header=header, store=store) is HTTPStatus.UNAUTHORIZED
    assert store.items == {}


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        {"update_id": 2},
        {"update_id": 3, "message": UPDATE["message"] | {"chat": {"id": 5}}},
    ],
)
def test_malformed_or_ignored_updates_are_acknowledged(body):
    store = FakeMessageStore()
    assert handle(body, store=store) is HTTPStatus.OK
    assert store.items == {}


def test_storage_outage_asks_telegram_to_retry():
    class Down(FakeMessageStore):
        def add_if_new(self, message):
            raise TransientError("cosmos down")

    assert handle(UPDATE, store=Down()) is HTTPStatus.SERVICE_UNAVAILABLE


@pytest.fixture
def function_app(monkeypatch):
    path = Path(__file__).resolve().parents[2] / "functions" / "function_app.py"
    spec = importlib.util.spec_from_file_location("function_app", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", SECRET)
    monkeypatch.setenv("TELEGRAM_INVOICES_CHAT_ID", str(CHAT))
    monkeypatch.chdir(path.parent)  # no .env from the repo root
    return module


def test_function_webhook_wires_the_handler(function_app, monkeypatch):
    store = FakeMessageStore()
    monkeypatch.setattr(function_app, "_message_store", lambda: store)
    request = func.HttpRequest(
        method="POST",
        url="/api/telegram/webhook",
        headers={"X-Telegram-Bot-Api-Secret-Token": SECRET},
        body=json.dumps(UPDATE).encode(),
    )
    assert function_app.telegram_webhook(request).status_code == 200
    assert len(store.items) == 1


def test_function_timer_runs_the_processor(function_app, monkeypatch):
    now = datetime(2024, 6, 30, tzinfo=UTC)

    class Processor:
        def run(self):
            return RunSummary("r", now, now)

    monkeypatch.setattr(function_app, "build_processor", lambda settings, client: Processor())

    class Timer:
        past_due = True

    function_app.daily_run(Timer())


ERRORS = -1009999999999


def test_errors_group_keeps_only_replies():
    store = FakeMessageStore()

    def errors_update(message_id, reply_to=None):
        message = {**UPDATE["message"], "message_id": message_id, "chat": {"id": ERRORS}}
        if reply_to:
            message["reply_to_message"] = {
                "message_id": reply_to, "date": 1717236000, "chat": {"id": ERRORS},
            }  # fmt: skip
        return json.dumps({"update_id": message_id, "message": message}).encode()

    for body in (errors_update(1), errors_update(2, reply_to=99)):
        handle_update(
            body, SECRET, expected_secret=SECRET, invoices_chat_id=CHAT,
            store=store, errors_chat_id=ERRORS,
        )  # fmt: skip
    assert [(m.chat_id, m.message_id, m.reply_to_message_id) for m in store.items.values()] == [
        (ERRORS, 2, 99)
    ]
