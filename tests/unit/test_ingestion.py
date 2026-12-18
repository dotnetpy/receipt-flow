import json
from datetime import UTC, datetime

import pytest

from receipt_flow.pipeline.ingestion import TelegramUpdate, is_authentic, to_ingested
from receipt_flow.pipeline.records import MessageKind

CHAT = -1001234567890


def update(**message) -> TelegramUpdate:
    base = {"message_id": 7, "date": 1717236000, "chat": {"id": CHAT}, "from": {"id": 42}}
    return TelegramUpdate.model_validate({"update_id": 1, "message": base | message})


def ingest(upd: TelegramUpdate):
    return to_ingested(upd, invoices_chat_id=CHAT, raw=json.dumps({"update_id": 1}))


@pytest.mark.parametrize(
    ("header", "secret", "expected"),
    [
        ("s3cret", "s3cret", True),
        ("wrong", "s3cret", False),
        (None, "s3cret", False),
        ("", "", False),
    ],
)
def test_secret_header(header, secret, expected):
    assert is_authentic(header, secret) is expected


def test_text_message():
    msg = ingest(update(text="cimento 5€"))
    assert msg is not None
    assert (msg.kind, msg.text, msg.sender_id, msg.file_id) == (
        MessageKind.TEXT,
        "cimento 5€",
        42,
        None,
    )
    assert msg.sent_at == datetime.fromtimestamp(1717236000, tz=UTC)
    assert msg.raw_update


def test_photo_keeps_largest_size_and_caption():
    msg = ingest(
        update(
            caption="obra A",
            photo=[
                {"file_id": "small", "width": 90, "height": 90},
                {"file_id": "big", "width": 1280, "height": 960},
            ],
        )
    )
    assert msg is not None
    assert (msg.kind, msg.file_id, msg.mime_type, msg.text) == (
        MessageKind.PHOTO, "big", "image/jpeg", "obra A",
    )  # fmt: skip


def test_document_and_reply():
    msg = ingest(
        update(
            document={"file_id": "doc", "file_name": "ft.pdf", "mime_type": "application/pdf"},
            reply_to_message={"message_id": 3},
        )
    )
    assert msg is not None
    assert (msg.kind, msg.file_name, msg.reply_to_message_id) == (MessageKind.DOCUMENT, "ft.pdf", 3)


def test_other_content_is_kept_as_other():
    msg = ingest(update(sticker={"file_id": "x"}))
    assert msg is not None
    assert msg.kind is MessageKind.OTHER


@pytest.mark.parametrize(
    "upd",
    [
        TelegramUpdate.model_validate({"update_id": 1}),
        TelegramUpdate.model_validate(
            {
                "update_id": 1,
                "message": {"message_id": 1, "date": 0, "chat": {"id": 5}, "from": {"id": 1}},
            }
        ),
        TelegramUpdate.model_validate(
            {"update_id": 1, "message": {"message_id": 1, "date": 0, "chat": {"id": CHAT}}}
        ),
    ],
)
def test_ignored_updates(upd):
    assert ingest(upd) is None
