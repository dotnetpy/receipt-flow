"""Application records persisted or exchanged by the pipeline.

Kept separate from :mod:`receipt_flow.domain.models` because these describe the
*process* (messages, errors, runs, bills) rather than the content of a receipt.
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from receipt_flow.domain.models import ErrorReason, ErrorStatus, MessageStatus


class MessageKind(StrEnum):
    """Shape of a Telegram message."""

    TEXT = "text"
    PHOTO = "photo"
    DOCUMENT = "document"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class IngestedMessage:
    """A message from the invoices group, as stored by the webhook (bronze).

    Attributes:
        chat_id: Telegram chat id.
        message_id: Message id, unique within the chat.
        sender_id: Telegram user id of the sender.
        sent_at: When it was sent (UTC).
        kind: Text, photo, document or other.
        text: Message text or file caption.
        file_id: Telegram ``file_id`` of the largest photo or the document.
        file_name: Original document name, when given.
        mime_type: MIME type of the file.
        reply_to_message_id: Id of the message this replies to.
        status: Processing state.
        attempts: Failed processing attempts due to transient errors.
        raw_update: The original update as JSON text, for replays.
    """

    chat_id: int
    message_id: int
    sender_id: int
    sent_at: datetime
    kind: MessageKind
    text: str = ""
    file_id: str | None = None
    file_name: str | None = None
    mime_type: str | None = None
    reply_to_message_id: int | None = None
    status: MessageStatus = MessageStatus.PENDING
    attempts: int = 0
    raw_update: str = ""

    @property
    def key(self) -> str:
        """Stable id: ``<chat_id>:<message_id>``."""
        return f"{self.chat_id}:{self.message_id}"

    @property
    def has_file(self) -> bool:
        """Tell whether the message carries a photo or document."""
        return self.file_id is not None


@dataclass(frozen=True, slots=True)
class PipelineError:
    """A data error reported in the group, tracked until resolved (brief §8.6).

    Attributes:
        chat_id: Chat of the original message.
        message_id: Message the bot replied to (the document, or the first of a group).
        message_ids: All messages in the failed group.
        sender_id: Who sent it.
        reason: Main reason.
        status: Lifecycle state.
        created_at: When first reported (UTC).
        updated_at: Last change (UTC).
        detail: Technical detail for the dashboard (never sent to the group).
        notification_message_id: The bot's reply, so replies to it can be linked.
        alert_message_id: The alert in the errors group; replies to it are corrections.
        supplier_nif: Best-known supplier NIF, to match later corrections.
        total: Best-known total, to match later corrections.
        document_number: Best-known invoice number, to match resubmissions.
    """

    chat_id: int
    message_id: int
    message_ids: tuple[int, ...]
    sender_id: int
    reason: ErrorReason
    status: ErrorStatus
    created_at: datetime
    updated_at: datetime
    detail: str = ""
    notification_message_id: int | None = None
    alert_message_id: int | None = None  # the alert in the errors group
    supplier_nif: str | None = None
    total: Decimal | None = None
    document_number: str | None = None

    @property
    def key(self) -> str:
        """Stable id: ``<chat_id>:<message_id>``."""
        return f"{self.chat_id}:{self.message_id}"


@dataclass(frozen=True, slots=True)
class PurchaseTax:
    """A purchase tax configured in Odoo."""

    tax_id: int
    name: str
    rate: Decimal


@dataclass(frozen=True, slots=True)
class BillLine:
    """One draft bill line: the taxable base for a set of taxes."""

    description: str
    amount: Decimal
    tax_ids: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class BillDraft:
    """Everything needed to create a draft vendor bill (``account.move`` ``in_invoice``)."""

    partner_id: int
    reference: str
    invoice_date: date
    lines: tuple[BillLine, ...]
    note: str
    attachment_name: str | None = None
    attachment: bytes | None = None
    attachment_mime: str | None = None
    tags: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RunSummary:
    """Metrics for one processing run."""

    run_id: str
    started_at: datetime
    finished_at: datetime
    groups: int = 0
    posted: int = 0
    errors: int = 0
    ignored: int = 0
    deferred: int = 0
    by_source: dict[str, int] = field(default_factory=dict)
    resolved: int = 0
    report_date: date | None = None  # Lisbon business day whose report this run sent
