"""In-memory implementations of every port, for tests and ``run --dry-run``.

Fakes behave like the real services where the pipeline cares (idempotent inserts,
quota errors, ids) and record what was done so tests can assert on outcomes rather
than on call sequences.
"""

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from itertools import count
from zoneinfo import ZoneInfo

from receipt_flow.domain.models import (
    DuplicateKeys,
    ErrorStatus,
    ExtractedField,
    ExtractionSource,
    MessageStatus,
    ReceiptData,
)
from receipt_flow.domain.nif import normalize_nif
from receipt_flow.domain.vat_id import parse_vat_id
from receipt_flow.errors import QuotaExceededError
from receipt_flow.pipeline.records import (
    BillDraft,
    IngestedMessage,
    PipelineError,
    PurchaseTax,
    RunSummary,
)

_PENDING = frozenset({MessageStatus.PENDING, MessageStatus.RETRY})
_UNRESOLVED = frozenset({ErrorStatus.OPEN, ErrorStatus.RESUBMITTED})

LISBON = ZoneInfo("Europe/Lisbon")


@dataclass
class FakeMessageStore:
    """Message store keyed by ``chat:message``."""

    items: dict[str, IngestedMessage] = field(default_factory=dict)

    def add_if_new(self, message: IngestedMessage) -> bool:
        """Store unless present."""
        if message.key in self.items:
            return False
        self.items[message.key] = message
        return True

    def received_between(self, start: datetime, end: datetime) -> list[IngestedMessage]:
        """Messages sent in ``[start, end)``."""
        return [m for m in self.items.values() if start <= m.sent_at < end]

    def pending(self) -> list[IngestedMessage]:
        """Pending or retry messages."""
        return [m for m in self.items.values() if m.status in _PENDING]

    def get(self, chat_id: int, message_id: int) -> IngestedMessage | None:
        """Fetch one message."""
        return self.items.get(f"{chat_id}:{message_id}")

    def save(self, message: IngestedMessage) -> None:
        """Upsert."""
        self.items[message.key] = message


@dataclass
class FakeErrorStore:
    """Error store keyed by ``chat:message``."""

    items: dict[str, PipelineError] = field(default_factory=dict)

    def save(self, error: PipelineError) -> None:
        """Upsert."""
        self.items[error.key] = error

    def find_by_message(self, chat_id: int, message_id: int) -> PipelineError | None:
        """Match the original message or the bot's notification."""
        return next(
            (
                e
                for e in self.items.values()
                if e.chat_id == chat_id
                and (message_id in e.message_ids or message_id == e.notification_message_id)
            ),
            None,
        )

    def find_by_alert(self, alert_message_id: int) -> PipelineError | None:
        """Match the alert posted in the errors group."""
        return next(
            (e for e in self.items.values() if e.alert_message_id == alert_message_id), None
        )

    def unresolved(self) -> list[PipelineError]:
        """Open or resubmitted errors."""
        return [e for e in self.items.values() if e.status in _UNRESOLVED]


@dataclass
class FakePostedStore:
    """Posted bills."""

    items: list[tuple[DuplicateKeys, int, tuple[int, ...]]] = field(default_factory=list)

    def is_duplicate(self, keys: DuplicateKeys) -> bool:
        """Any shared key."""
        return any(keys.matches(existing) for existing, _, _ in self.items)

    def add(self, keys: DuplicateKeys, bill_id: int, message_ids: Sequence[int]) -> None:
        """Remember a bill."""
        self.items.append((keys, bill_id, tuple(message_ids)))


@dataclass
class FakeRunStore:
    """Run summaries."""

    items: list[RunSummary] = field(default_factory=list)

    def save(self, run: RunSummary) -> None:
        """Append."""
        self.items.append(run)

    def runs_on(self, day: date) -> list[RunSummary]:
        """Runs whose Lisbon start date is ``day``."""
        return [r for r in self.items if r.started_at.astimezone(LISBON).date() == day]

    def report_sent_on(self, day: date) -> bool:
        """Any run that sent that day's report."""
        return any(run.report_date == day for run in self.items)


@dataclass
class FakeFileStore:
    """Blob storage in a dict."""

    items: dict[str, tuple[bytes, str]] = field(default_factory=dict)

    def put(self, path: str, content: bytes, content_type: str) -> None:
        """Write."""
        self.items[path] = (content, content_type)

    def get(self, path: str) -> bytes:
        """Read; ``KeyError`` when missing."""
        return self.items[path][0]


@dataclass
class SentMessage:
    """A message or document the fake bot sent."""

    message_id: int
    chat_id: int
    text: str
    reply_to: int | None = None
    filename: str | None = None
    copied_from: int | None = None


@dataclass
class FakeMessenger:
    """Telegram bot: serves files from a dict and records what it sends."""

    files: dict[str, bytes] = field(default_factory=dict)
    sent: list[SentMessage] = field(default_factory=list)
    _ids: Iterator[int] = field(default_factory=lambda: count(900_000))

    def download_file(self, file_id: str) -> bytes:
        """Return the file registered under ``file_id``."""
        return self.files[file_id]

    def send_message(self, chat_id: int, text: str, reply_to: int | None = None) -> int:
        """Record a message."""
        message_id = next(self._ids)
        self.sent.append(SentMessage(message_id, chat_id, text, reply_to))
        return message_id

    def copy_message(self, to_chat: int, from_chat: int, message_id: int, caption: str) -> int:
        """Record a copy (the caption is the text)."""
        del from_chat
        new_id = next(self._ids)
        self.sent.append(SentMessage(new_id, to_chat, caption, copied_from=message_id))
        return new_id

    def send_document(self, chat_id: int, filename: str, content: bytes, caption: str) -> int:
        """Record a document."""
        del content
        message_id = next(self._ids)
        self.sent.append(SentMessage(message_id, chat_id, caption, filename=filename))
        return message_id


class FakeQrDecoder:
    """Treats files whose bytes are an AT payload as a QR code (synthetic fixtures)."""

    def decode(self, content: bytes, mime_type: str) -> list[str]:
        """Return the payload when the file is a synthetic QR, else nothing."""
        del mime_type
        text = content.decode("utf-8", errors="ignore")
        return [text] if text.startswith("A:") else []


@dataclass
class FakeDocumentAnalyzer:
    """Returns canned results by file content; raises when out of quota."""

    results: dict[bytes, ReceiptData] = field(default_factory=dict)
    quota_exhausted: bool = False
    calls: int = 0

    def analyze(self, content: bytes, mime_type: str) -> ReceiptData:
        """Canned result or empty data."""
        del mime_type
        self.calls += 1
        if self.quota_exhausted:
            msg = "docintel quota"
            raise QuotaExceededError(msg)
        return self.results.get(content, ReceiptData())


@dataclass
class FakeLlm:
    """Returns canned results; raises when out of quota."""

    documents: dict[bytes, ReceiptData] = field(default_factory=dict)
    texts: dict[str, ReceiptData] = field(default_factory=dict)
    quota_exhausted: bool = False
    calls: list[tuple[str, ...]] = field(default_factory=list)

    def complete_document(
        self, content: bytes, mime_type: str, partial: ReceiptData, fields: Sequence[str]
    ) -> ReceiptData:
        """Canned result for the file."""
        del mime_type, partial
        self._check(fields)
        return self.documents.get(content, ReceiptData())

    def complete_text(self, text: str, partial: ReceiptData, fields: Sequence[str]) -> ReceiptData:
        """Canned result for the text."""
        del partial
        self._check(fields)
        return self.texts.get(text, ReceiptData())

    def _check(self, fields: Sequence[str]) -> None:
        self.calls.append(tuple(fields))
        if self.quota_exhausted:
            msg = "gemini daily quota"
            raise QuotaExceededError(msg)


@dataclass
class FakePartner:
    """A supplier in the fake Odoo."""

    partner_id: int
    nif: str | None
    name: str
    tags: tuple[str, ...] = ()


@dataclass
class FakeAccounting:
    """Odoo with partners, taxes and created bills in memory."""

    taxes: list[PurchaseTax] = field(default_factory=list)
    partners: list[FakePartner] = field(default_factory=list)
    bills: dict[int, BillDraft] = field(default_factory=dict)
    fail_with: Callable[[], Exception] | None = None
    _ids: Iterator[int] = field(default_factory=lambda: count(1))

    def purchase_taxes(self) -> list[PurchaseTax]:
        """Configured taxes."""
        return list(self.taxes)

    def find_partner(self, nif: str | None, name: str | None) -> int | None:
        """By NIF first, then exact name."""
        for partner in self.partners:
            if nif and partner.nif == normalize_nif(nif):
                return partner.partner_id
        if nif and parse_vat_id(nif) is not None:
            return None  # like Odoo: a known VAT id never falls back to the name
        for partner in self.partners:
            if name and partner.name == name:
                return partner.partner_id
        return None

    def create_partner(self, nif: str, name: str) -> int:
        """Create a tagged supplier."""
        partner = FakePartner(next(self._ids), normalize_nif(nif), name, ("Criado via Telegram",))
        self.partners.append(partner)
        return partner.partner_id

    def bill_exists(self, partner_id: int, reference: str) -> bool:
        """Same partner and reference."""
        return any(
            b.partner_id == partner_id and b.reference == reference for b in self.bills.values()
        )

    def create_draft_bill(self, draft: BillDraft) -> int:
        """Store the draft; optionally fail."""
        if self.fail_with is not None:
            raise self.fail_with()
        bill_id = next(self._ids)
        self.bills[bill_id] = draft
        return bill_id


def doubtful(data: ReceiptData, confidence: float = 0.5) -> ReceiptData:
    """Copy ``data`` with every field's confidence lowered (test helper)."""
    lowered = {
        name: replace(value, confidence=confidence)
        for name in ReceiptData.field_names()
        if isinstance(value := getattr(data, name), ExtractedField)
    }
    return replace(data, **lowered)


def from_source(data: ReceiptData, source: ExtractionSource, confidence: float) -> ReceiptData:
    """Copy ``data`` re-labelled as coming from ``source`` (test helper)."""
    relabelled = {
        name: replace(value, source=source, confidence=confidence)
        for name in ReceiptData.field_names()
        if isinstance(value := getattr(data, name), ExtractedField)
    }
    return replace(data, **relabelled)
