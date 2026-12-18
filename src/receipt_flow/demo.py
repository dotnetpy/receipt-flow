"""End-to-end dry run over in-memory fakes and synthetic data (``run --dry-run``).

Shows every path of the pipeline without touching any external service: a QR invoice,
an OCR receipt, a Gemini-completed receipt, a duplicate, a text-only purchase, an
unreadable photo, and an irrelevant message.
"""

import random
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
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
from receipt_flow.domain.models import ExtractedField, ExtractionSource, ReceiptData, VatLine
from receipt_flow.extraction.cascade import ExtractionCascade
from receipt_flow.pipeline.processor import Processor, ProcessorConfig
from receipt_flow.pipeline.records import IngestedMessage, MessageKind, PurchaseTax, RunSummary
from receipt_flow.synthetic import SyntheticInvoice, make_nif

CHAT_ID = -1000000000001
ERRORS_CHAT_ID = -1000000000002
SENDER = 1
NOW = datetime(2024, 6, 28, 20, tzinfo=UTC)
TAXES = [
    PurchaseTax(1, "IVA 6%", Decimal(6)),
    PurchaseTax(2, "IVA 13%", Decimal(13)),
    PurchaseTax(3, "IVA 23%", Decimal(23)),
]


@dataclass
class DemoResult:
    """What the dry run produced."""

    summary: RunSummary
    messenger: FakeMessenger
    accounting: FakeAccounting
    errors: FakeErrorStore


def run_demo(seed: int = 7) -> DemoResult:
    """Run the pipeline once over a synthetic day of messages."""
    rng = random.Random(seed)  # noqa: S311 - synthetic demo data, not security
    supplier, buyer = make_nif(rng), make_nif(rng)
    invoice = SyntheticInvoice(supplier, buyer, NOW.date() - timedelta(days=2))
    qr_file = invoice.qr_payload().encode()
    ocr_file, llm_file, blurry_file = b"\xff\xd8ocr", b"\xff\xd8llm", b"\xff\xd8blurry"
    source = ExtractionSource
    ocr = _receipt(supplier, buyer, invoice.issue_date, source.DOCINTEL, 0.95)
    analyzer = FakeDocumentAnalyzer(
        results={
            ocr_file: ocr,
            llm_file: _receipt(supplier, buyer, invoice.issue_date, source.DOCINTEL, 0.4),
        }
    )
    llm = FakeLlm(
        documents={llm_file: _receipt(supplier, buyer, invoice.issue_date, source.GEMINI, 0.85)}
    )
    messenger = FakeMessenger(
        files={
            "qr": qr_file,
            "qr-again": qr_file,
            "ocr": ocr_file,
            "llm": llm_file,
            "blurry": blurry_file,
        }
    )
    accounting = FakeAccounting(
        taxes=TAXES, partners=[FakePartner(10, supplier, "Fornecedor Demo")]
    )
    messages = FakeMessageStore()
    for item in (
        _message(1, 0, file_id="qr", text="obra A"),
        _message(2, 30, file_id="ocr"),
        _message(3, 60, file_id="llm"),
        _message(4, 90, file_id="qr-again"),
        _message(5, 120, text=f"10 sacos cimento, Loja Demo, 45,90€, NIF {supplier}"),
        _message(6, 150, file_id="blurry"),
        _message(7, 180, text="bom dia a todos"),
    ):
        messages.add_if_new(item)
    errors = FakeErrorStore()
    processor = Processor(
        messages=messages,
        errors=errors,
        posted=FakePostedStore(),
        runs=FakeRunStore(),
        files=FakeFileStore(),
        messenger=messenger,
        accounting=accounting,
        cascade=ExtractionCascade(FakeQrDecoder(), analyzer, llm, threshold=0.8),
        config=ProcessorConfig(errors_chat_id=ERRORS_CHAT_ID),
        clock=lambda: NOW,
    )
    return DemoResult(processor.run(), messenger, accounting, errors)


def _receipt(
    supplier: str, buyer: str, issued: date, source: ExtractionSource, confidence: float
) -> ReceiptData:
    def field[T](value: T) -> ExtractedField[T]:
        return ExtractedField(value, source, confidence)

    return ReceiptData(
        supplier_nif=field(supplier),
        buyer_nif=field(buyer),
        document_number=field(f"FS {source.value.upper()}/1"),
        issue_date=field(issued),
        vat_lines=field((VatLine(Decimal("37.32"), Decimal("8.58")),)),
        total=field(Decimal("45.90")),
    )


def _message(
    message_id: int, minutes: int, *, file_id: str | None = None, text: str = ""
) -> IngestedMessage:
    return IngestedMessage(
        chat_id=CHAT_ID,
        message_id=message_id,
        sender_id=SENDER,
        sent_at=NOW.replace(hour=8) + timedelta(minutes=minutes),
        kind=MessageKind.PHOTO if file_id else MessageKind.TEXT,
        text=text,
        file_id=file_id,
        mime_type="image/jpeg" if file_id else None,
    )
