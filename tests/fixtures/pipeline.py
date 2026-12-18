"""Builders for pipeline tests: messages and a processor wired with fakes."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from receipt_flow.adapters.fakes import (
    FakeAccounting,
    FakeDocumentAnalyzer,
    FakeErrorStore,
    FakeFileStore,
    FakeLlm,
    FakeMessageStore,
    FakeMessenger,
    FakePartner,
    FakePostedStore,
    FakeQrDecoder,
    FakeRunStore,
)
from receipt_flow.extraction.cascade import ExtractionCascade
from receipt_flow.pipeline.processor import Processor, ProcessorConfig
from receipt_flow.pipeline.records import IngestedMessage, MessageKind, PurchaseTax

CHAT_ID = -1001234567890
ERRORS_CHAT_ID = -1009876543210
SENDER = 1001
NOW = datetime(2024, 6, 30, 20, 0, tzinfo=UTC)
SUPPLIER_NIF = "501234560"
BUYER_NIF = "509876544"
TAXES = [
    PurchaseTax(1, "IVA 6%", Decimal(6)),
    PurchaseTax(2, "IVA 13%", Decimal(13)),
    PurchaseTax(3, "IVA 23%", Decimal(23)),
    PurchaseTax(4, "Isento", Decimal(0)),
]


def message(
    message_id: int,
    *,
    text: str = "",
    file_id: str | None = None,
    mime_type: str | None = None,
    minutes: float = 0,
    sender: int = SENDER,
    reply_to: int | None = None,
) -> IngestedMessage:
    """Build a pending message sent ``minutes`` after 10:00 UTC on the test day."""
    kind = MessageKind.TEXT
    if file_id is not None:
        kind = MessageKind.PHOTO if mime_type == "image/jpeg" else MessageKind.DOCUMENT
    return IngestedMessage(
        chat_id=CHAT_ID,
        message_id=message_id,
        sender_id=sender,
        sent_at=NOW.replace(hour=10) + timedelta(minutes=minutes),
        kind=kind,
        text=text,
        file_id=file_id,
        mime_type=mime_type if file_id else None,
        reply_to_message_id=reply_to,
    )


@dataclass
class Harness:
    """A processor wired with fakes, plus handles to inspect them."""

    messages: FakeMessageStore = field(default_factory=FakeMessageStore)
    errors: FakeErrorStore = field(default_factory=FakeErrorStore)
    posted: FakePostedStore = field(default_factory=FakePostedStore)
    runs: FakeRunStore = field(default_factory=FakeRunStore)
    files: FakeFileStore = field(default_factory=FakeFileStore)
    messenger: FakeMessenger = field(default_factory=FakeMessenger)
    analyzer: FakeDocumentAnalyzer = field(default_factory=FakeDocumentAnalyzer)
    llm: FakeLlm = field(default_factory=FakeLlm)
    accounting: FakeAccounting = field(
        default_factory=lambda: FakeAccounting(
            taxes=list(TAXES), partners=[FakePartner(500, SUPPLIER_NIF, "Fornecedor Teste")]
        )
    )
    config: ProcessorConfig = field(
        # Replies on: these tests cover the reply-based correction flow; the default
        # (silent invoices group) is covered in test_processor_notices.py.
        default_factory=lambda: ProcessorConfig(
            errors_chat_id=ERRORS_CHAT_ID, invoices_group_replies=True
        )
    )
    now: datetime = NOW

    def processor(self) -> Processor:
        """Build a processor over the current fakes."""
        cascade = ExtractionCascade(FakeQrDecoder(), self.analyzer, self.llm, threshold=0.8)
        return Processor(
            messages=self.messages,
            errors=self.errors,
            posted=self.posted,
            runs=self.runs,
            files=self.files,
            messenger=self.messenger,
            accounting=self.accounting,
            cascade=cascade,
            config=self.config,
            clock=lambda: self.now,
        )

    def add(self, *messages: IngestedMessage) -> None:
        """Store messages as pending."""
        for item in messages:
            self.messages.add_if_new(item)

    def add_file(self, file_id: str, content: bytes) -> None:
        """Make a file downloadable from the fake bot."""
        self.messenger.files[file_id] = content

    def replies(self) -> list[str]:
        """Texts the bot sent to the invoices group."""
        return [m.text for m in self.messenger.sent if m.chat_id == CHAT_ID]
