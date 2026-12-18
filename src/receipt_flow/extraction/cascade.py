"""Extraction cascade orchestration (brief §8.3).

Documents: AT QR code → Document Intelligence → Gemini. Texts: rules → Gemini. Each
layer runs only when the merged result still has missing or doubtful fields, or fails
validation. Quota handling:

* Document Intelligence out of quota → skip to Gemini.
* Gemini out of quota → :class:`QuotaExceededError` propagates; the record stays
  ``PENDING`` for the next run (it is not an error).
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from receipt_flow.domain.models import (
    ErrorReason,
    ExtractionSource,
    MergeResult,
    ReceiptData,
    ValidationIssue,
)
from receipt_flow.errors import QrPayloadError, QuotaExceededError
from receipt_flow.extraction.merge import fields_to_escalate, merge_layers
from receipt_flow.extraction.qr_at import parse_qr_payload, qr_to_receipt
from receipt_flow.extraction.text_rules import extract_from_text
from receipt_flow.ports import DocumentAnalyzer, LlmExtractor, QrDecoder

logger = logging.getLogger(__name__)

type Validator = Callable[[ReceiptData], tuple[ValidationIssue, ...]]

# Validation failures that another layer may fix by re-reading these fields.
_FIELDS_BY_REASON: dict[ErrorReason, tuple[str, ...]] = {
    ErrorReason.MISSING_SUPPLIER: ("supplier_nif", "supplier_name"),
    ErrorReason.INVALID_SUPPLIER_NIF: ("supplier_nif",),
    ErrorReason.MISSING_BUYER_NIF: ("buyer_nif",),
    ErrorReason.INVALID_BUYER_NIF: ("buyer_nif",),
    ErrorReason.MISSING_DATE: ("issue_date",),
    ErrorReason.MISSING_TOTAL: ("total",),
    ErrorReason.MISSING_VAT: ("vat_lines", "total_vat"),
    ErrorReason.TOTALS_MISMATCH: ("vat_lines", "total_vat", "total"),
}


@dataclass(frozen=True, slots=True)
class CascadeResult:
    """Merged extraction plus the layers that ran."""

    merge: MergeResult
    layers_run: tuple[ExtractionSource, ...]

    @property
    def data(self) -> ReceiptData:
        """Merged data."""
        return self.merge.data


class ExtractionCascade:
    """Runs the extraction layers in order until the result is good enough.

    Args:
        qr_decoder: Finds QR codes in files.
        analyzer: Document Intelligence layer.
        llm: Gemini layer.
        threshold: Minimum trusted confidence.
    """

    def __init__(
        self,
        qr_decoder: QrDecoder,
        analyzer: DocumentAnalyzer,
        llm: LlmExtractor,
        threshold: float,
    ) -> None:
        self._qr_decoder = qr_decoder
        self._analyzer = analyzer
        self._llm = llm
        self._threshold = threshold

    def from_document(self, content: bytes, mime_type: str, validator: Validator) -> CascadeResult:
        """Extract from an image or PDF.

        Args:
            content: File bytes.
            mime_type: File MIME type.
            validator: Validation used as an escalation criterion.

        Returns:
            The merged result.

        Raises:
            QuotaExceededError: Gemini is out of quota (defer to the next run).
        """
        layers: list[ReceiptData] = []
        run: list[ExtractionSource] = []
        qr_data = self._read_qr(content, mime_type)
        if qr_data is not None:
            layers.append(qr_data)
            run.append(ExtractionSource.QR)
        if self._pending(layers, validator):
            try:
                layers.append(self._analyzer.analyze(content, mime_type))
                run.append(ExtractionSource.DOCINTEL)
            except QuotaExceededError:
                logger.warning("document intelligence quota exhausted; escalating to llm")
        if pending := self._pending(layers, validator):
            partial = merge_layers(layers, threshold=self._threshold).data
            layers.append(self._llm.complete_document(content, mime_type, partial, pending))
            run.append(ExtractionSource.GEMINI)
        return CascadeResult(merge_layers(layers, threshold=self._threshold), tuple(run))

    def from_text(self, text: str, message_date: date, validator: Validator) -> CascadeResult:
        """Extract from a purchase message.

        Args:
            text: Message text.
            message_date: Business date of the message.
            validator: Validation used as an escalation criterion.

        Returns:
            The merged result.

        Raises:
            QuotaExceededError: Gemini is out of quota (defer to the next run).
        """
        layers = [extract_from_text(text, message_date=message_date)]
        run = [ExtractionSource.RULES]
        if pending := self._pending(layers, validator):
            partial = merge_layers(layers, threshold=self._threshold).data
            layers.append(self._llm.complete_text(text, partial, pending))
            run.append(ExtractionSource.GEMINI)
        return CascadeResult(merge_layers(layers, threshold=self._threshold), tuple(run))

    def _read_qr(self, content: bytes, mime_type: str) -> ReceiptData | None:
        for payload in self._qr_decoder.decode(content, mime_type):
            try:
                return qr_to_receipt(parse_qr_payload(payload))
            except QrPayloadError:
                logger.info("ignoring a QR code that is not an AT invoice code")
        return None

    def _pending(self, layers: list[ReceiptData], validator: Validator) -> tuple[str, ...]:
        if not layers:
            return ReceiptData.field_names()
        result = merge_layers(layers, threshold=self._threshold)
        fields = list(fields_to_escalate(result.data, threshold=self._threshold))
        fields.extend(result.conflicts)
        for issue in validator(result.data):
            fields.extend(_FIELDS_BY_REASON.get(issue.reason, ()))
        return tuple(dict.fromkeys(fields))
