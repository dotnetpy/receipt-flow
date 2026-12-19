"""Webhook ingestion: validate and convert Telegram updates (brief §8.1).

The webhook must answer fast, so this module only authenticates, filters and reshapes
the update; all heavy work happens in the daily run.
"""

import hmac
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field

from receipt_flow.pipeline.records import IngestedMessage, MessageKind

PHOTO_MIME = "image/jpeg"


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class TelegramUser(_Model):
    """Sender (only the id is kept)."""

    id: int


class TelegramChat(_Model):
    """Chat a message belongs to."""

    id: int


class TelegramPhotoSize(_Model):
    """One resolution of a photo."""

    file_id: str
    file_size: int | None = None
    width: int = 0
    height: int = 0


class TelegramDocument(_Model):
    """A file sent as a document."""

    file_id: str
    file_name: str | None = None
    mime_type: str | None = None
    file_size: int | None = None


class TelegramReply(_Model):
    """The message being replied to (only its id is used)."""

    message_id: int


class TelegramMessage(_Model):
    """The subset of a Telegram ``Message`` the pipeline needs."""

    message_id: int
    date: int
    chat: TelegramChat
    sender: TelegramUser | None = Field(default=None, alias="from")
    text: str | None = None
    caption: str | None = None
    photo: list[TelegramPhotoSize] | None = None
    document: TelegramDocument | None = None
    reply_to_message: TelegramReply | None = None


class TelegramUpdate(_Model):
    """A Telegram ``Update``; only new messages are processed."""

    update_id: int
    message: TelegramMessage | None = None


def is_authentic(header_value: str | None, expected_secret: str) -> bool:
    """Check the ``X-Telegram-Bot-Api-Secret-Token`` header in constant time.

    Args:
        header_value: Header received, if any.
        expected_secret: Secret configured with ``setWebhook``.

    Returns:
        True only when both are non-empty and equal.
    """
    if not header_value or not expected_secret:
        return False
    return hmac.compare_digest(header_value.encode(), expected_secret.encode())


def to_ingested(
    update: TelegramUpdate, *, invoices_chat_id: int, raw: str, errors_chat_id: int | None = None
) -> IngestedMessage | None:
    """Convert an update into a stored message, or ``None`` when it must be ignored.

    Ignored: updates without a new message (edits, joins), other chats and messages
    without a sender. In the errors group only replies are kept: they are corrections
    to an alert.

    Args:
        update: Parsed update.
        invoices_chat_id: The chat where invoices are sent.
        raw: The original JSON, kept for replays.
        errors_chat_id: The errors group, whose replies are accepted as corrections.

    Returns:
        The message with status ``PENDING``, or ``None``.
    """
    message = update.message
    if message is None or message.sender is None:
        return None
    correction = (
        errors_chat_id is not None
        and message.chat.id == errors_chat_id
        and message.reply_to_message is not None
    )
    if message.chat.id != invoices_chat_id and not correction:
        return None
    kind, file_id, file_name, mime_type = _file_info(message)
    return IngestedMessage(
        chat_id=message.chat.id,
        message_id=message.message_id,
        sender_id=message.sender.id,
        sent_at=datetime.fromtimestamp(message.date, tz=UTC),
        kind=kind,
        text=message.text or message.caption or "",
        file_id=file_id,
        file_name=file_name,
        mime_type=mime_type,
        reply_to_message_id=None
        if message.reply_to_message is None
        else message.reply_to_message.message_id,
        raw_update=raw,
    )


def _file_info(
    message: TelegramMessage,
) -> tuple[MessageKind, str | None, str | None, str | None]:
    if message.photo:
        largest = max(message.photo, key=lambda size: size.width * size.height)
        return MessageKind.PHOTO, largest.file_id, None, PHOTO_MIME
    if message.document is not None:
        document = message.document
        return MessageKind.DOCUMENT, document.file_id, document.file_name, document.mime_type
    if message.text:
        return MessageKind.TEXT, None, None, None
    return MessageKind.OTHER, None, None, None
