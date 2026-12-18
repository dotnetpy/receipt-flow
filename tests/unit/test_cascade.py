from datetime import date
from decimal import Decimal

import pytest

from receipt_flow.adapters.fakes import FakeDocumentAnalyzer, FakeLlm, FakeQrDecoder
from receipt_flow.domain.models import (
    ErrorReason,
    ExtractedField,
    ExtractionSource,
    ReceiptData,
    ValidationIssue,
)
from receipt_flow.errors import QuotaExceededError
from receipt_flow.extraction.cascade import ExtractionCascade
from tests.fixtures.synthetic import SyntheticInvoice

INVOICE = SyntheticInvoice("501234560", "509876544", date(2024, 6, 1))
QR_FILE = INVOICE.qr_payload().encode()
PHOTO = b"\xff\xd8 photo without qr"
GEMINI = ExtractionSource.GEMINI
DOCINTEL = ExtractionSource.DOCINTEL


def ok(_data: ReceiptData) -> tuple[ValidationIssue, ...]:
    return ()


def cascade(analyzer=None, llm=None) -> ExtractionCascade:
    return ExtractionCascade(
        FakeQrDecoder(), analyzer or FakeDocumentAnalyzer(), llm or FakeLlm(), threshold=0.8
    )


def complete(source: ExtractionSource, confidence: float = 0.9) -> ReceiptData:
    return ReceiptData(
        supplier_nif=ExtractedField("501234560", source, confidence),
        issue_date=ExtractedField(date(2024, 6, 1), source, confidence),
        total_vat=ExtractedField(Decimal("2.30"), source, confidence),
        total=ExtractedField(Decimal("12.30"), source, confidence),
    )


def test_qr_alone_is_enough():
    analyzer, llm = FakeDocumentAnalyzer(), FakeLlm()
    result = cascade(analyzer, llm).from_document(QR_FILE, "image/jpeg", ok)
    assert result.layers_run == (ExtractionSource.QR,)
    assert (analyzer.calls, llm.calls) == (0, [])
    assert result.data.total is not None
    assert result.data.total.value == INVOICE.total


def test_without_qr_docintel_runs():
    analyzer = FakeDocumentAnalyzer(results={PHOTO: complete(DOCINTEL)})
    result = cascade(analyzer).from_document(PHOTO, "image/jpeg", ok)
    assert result.layers_run == (DOCINTEL,)


def test_doubtful_docintel_escalates_to_gemini_with_only_pending_fields():
    partial = complete(DOCINTEL)
    partial = ReceiptData(
        supplier_nif=partial.supplier_nif,
        issue_date=partial.issue_date,
        total_vat=partial.total_vat,
        total=ExtractedField(Decimal("12.30"), DOCINTEL, 0.4),
    )
    llm = FakeLlm(documents={PHOTO: complete(GEMINI)})
    result = cascade(FakeDocumentAnalyzer(results={PHOTO: partial}), llm).from_document(
        PHOTO, "image/jpeg", ok
    )
    assert result.layers_run == (DOCINTEL, GEMINI)
    assert llm.calls == [("total",)]
    assert result.data.total is not None
    assert result.data.total.source is GEMINI


def test_docintel_quota_skips_to_gemini():
    llm = FakeLlm(documents={PHOTO: complete(GEMINI)})
    analyzer = FakeDocumentAnalyzer(quota_exhausted=True)
    result = cascade(analyzer, llm).from_document(PHOTO, "image/jpeg", ok)
    assert result.layers_run == (GEMINI,)


def test_gemini_quota_propagates():
    with pytest.raises(QuotaExceededError):
        cascade(llm=FakeLlm(quota_exhausted=True)).from_document(PHOTO, "image/jpeg", ok)


def test_validation_failure_escalates_mapped_fields():
    llm = FakeLlm()

    def missing_buyer(_data: ReceiptData) -> tuple[ValidationIssue, ...]:
        return (ValidationIssue(ErrorReason.MISSING_BUYER_NIF),)

    cascade(llm=llm).from_document(QR_FILE, "image/jpeg", missing_buyer)
    assert llm.calls[-1] == ("buyer_nif",)


def test_non_at_qr_is_ignored():
    analyzer = FakeDocumentAnalyzer(results={b"A:broken": complete(DOCINTEL)})
    result = cascade(analyzer).from_document(b"A:broken", "image/png", ok)
    assert result.layers_run == (DOCINTEL,)


def test_text_rules_then_gemini():
    text = "areia, 12,30€, NIF 501234560"
    llm = FakeLlm(texts={text: complete(GEMINI)})
    result = cascade(llm=llm).from_text(text, date(2024, 6, 1), ok)
    assert result.layers_run == (ExtractionSource.RULES, GEMINI)
    assert "total_vat" in llm.calls[0]


def test_trusted_text_needs_no_llm():
    text = "areia, 12,30€, NIF 501234560"
    llm = FakeLlm()

    def ok_when_vat(_data: ReceiptData) -> tuple[ValidationIssue, ...]:
        return ()

    result = cascade(llm=llm).from_text(text + " iva 2,30€ total", date(2024, 6, 1), ok_when_vat)
    assert ExtractionSource.RULES in result.layers_run
