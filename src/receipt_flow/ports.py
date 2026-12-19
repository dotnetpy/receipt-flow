"""Interfaces between the core and the outside world (hexagonal ports).

The pipeline depends only on these protocols; adapters implement them for Telegram,
Odoo, Cosmos DB, Blob Storage, Document Intelligence and Gemini, and
:mod:`receipt_flow.adapters.fakes` implements them in memory for tests and dry runs.
"""

from collections.abc import Sequence
from datetime import date, datetime
from typing import Protocol

from receipt_flow.domain.models import DuplicateKeys, ReceiptData
from receipt_flow.pipeline.records import (
    BillDraft,
    IngestedMessage,
    PipelineError,
    PurchaseTax,
    RunSummary,
)


class MessageStore(Protocol):
    """Bronze layer: ingested Telegram messages."""

    def add_if_new(self, message: IngestedMessage) -> bool:
        """Store a message unless it exists; return True when stored (idempotent)."""
        ...

    def received_between(self, start: datetime, end: datetime) -> list[IngestedMessage]:
        """Messages sent in ``[start, end)`` (any status), for the daily reconciliation."""
        ...

    def pending(self) -> list[IngestedMessage]:
        """Messages awaiting processing (``PENDING`` or ``RETRY``)."""
        ...

    def get(self, chat_id: int, message_id: int) -> IngestedMessage | None:
        """Fetch one message."""
        ...

    def save(self, message: IngestedMessage) -> None:
        """Upsert a message."""
        ...


class ErrorStore(Protocol):
    """Data errors reported to the group and their lifecycle."""

    def save(self, error: PipelineError) -> None:
        """Upsert an error."""
        ...

    def find_by_message(self, chat_id: int, message_id: int) -> PipelineError | None:
        """Error raised for a message (or its notification), if any."""
        ...

    def find_by_alert(self, alert_message_id: int) -> PipelineError | None:
        """Error whose alert in the errors group is ``alert_message_id``."""
        ...

    def unresolved(self) -> list[PipelineError]:
        """Errors still ``OPEN`` or ``RESUBMITTED``."""
        ...


class PostedStore(Protocol):
    """Gold layer: bills posted to Odoo, used for duplicate detection."""

    def is_duplicate(self, keys: DuplicateKeys) -> bool:
        """Tell whether a bill with any of these keys was already posted."""
        ...

    def add(self, keys: DuplicateKeys, bill_id: int, message_ids: Sequence[int]) -> None:
        """Remember a posted bill."""
        ...


class RunStore(Protocol):
    """Run metrics for the dashboard."""

    def save(self, run: RunSummary) -> None:
        """Persist a run summary."""
        ...

    def runs_on(self, day: date) -> list[RunSummary]:
        """Runs started on ``day`` (Lisbon business day)."""
        ...

    def report_sent_on(self, day: date) -> bool:
        """Whether a run already sent the daily report for ``day`` (Lisbon)."""
        ...


class FileStore(Protocol):
    """Raw files and reports (Blob Storage)."""

    def put(self, path: str, content: bytes, content_type: str) -> None:
        """Write a file, overwriting it."""
        ...

    def get(self, path: str) -> bytes:
        """Read a file."""
        ...


class Messenger(Protocol):
    """Telegram Bot API operations the pipeline needs."""

    def download_file(self, file_id: str) -> bytes:
        """Download a file sent to the group."""
        ...

    def send_message(self, chat_id: int, text: str, reply_to: int | None = None) -> int:
        """Send a message; return its id."""
        ...

    def copy_message(self, to_chat: int, from_chat: int, message_id: int, caption: str) -> int:
        """Copy a message (its file, no re-upload) with a new caption; return the new id."""
        ...

    def send_document(self, chat_id: int, filename: str, content: bytes, caption: str) -> int:
        """Send a file; return the message id."""
        ...


class QrDecoder(Protocol):
    """Finds and decodes QR codes in images and PDFs."""

    def decode(self, content: bytes, mime_type: str) -> list[str]:
        """Return the text of every QR code found."""
        ...


class DocumentAnalyzer(Protocol):
    """OCR layer (Document Intelligence)."""

    def analyze(self, content: bytes, mime_type: str) -> ReceiptData:
        """Extract receipt data; raise ``QuotaExceededError`` when out of quota."""
        ...


class LlmExtractor(Protocol):
    """LLM layer (Gemini): fills only missing or doubtful fields."""

    def complete_document(
        self, content: bytes, mime_type: str, partial: ReceiptData, fields: Sequence[str]
    ) -> ReceiptData:
        """Extract ``fields`` from a document, given what is known."""
        ...

    def complete_text(self, text: str, partial: ReceiptData, fields: Sequence[str]) -> ReceiptData:
        """Extract ``fields`` from a purchase message, given what is known."""
        ...


class Accounting(Protocol):
    """Odoo operations (JSON-2 or XML-RPC behind one interface)."""

    def purchase_taxes(self) -> list[PurchaseTax]:
        """Active purchase taxes with percentage amounts."""
        ...

    def find_partner(self, nif: str | None, name: str | None) -> int | None:
        """Find a supplier by NIF (``PT`` + NIF) or exact name."""
        ...

    def create_partner(self, nif: str, name: str) -> int:
        """Create a supplier company tagged as created via Telegram."""
        ...

    def bill_exists(self, partner_id: int, reference: str) -> bool:
        """Tell whether a vendor bill with this reference exists for the partner."""
        ...

    def create_draft_bill(self, draft: BillDraft) -> int:
        """Create a draft vendor bill with its attachment; return its id."""
        ...
