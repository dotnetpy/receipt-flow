"""Combine the outputs of cascade layers and decide when to escalate (brief §8.3).

Layers are passed in cascade order (QR, Document Intelligence, Gemini or rules, Gemini).
For each field the first value at or above the confidence threshold wins; otherwise the
most confident value is kept so a later layer can confirm or replace it. Two
high-confidence values that disagree on a critical field are a conflict: the record is
reported instead of posted.
"""

from collections.abc import Sequence
from dataclasses import replace
from decimal import Decimal

from receipt_flow.domain.models import ExtractedField, MergeResult, ReceiptData
from receipt_flow.domain.nif import normalize_nif

DEFAULT_CONFIDENCE_THRESHOLD = 0.8

CRITICAL_FIELDS: tuple[str, ...] = ("supplier_nif", "issue_date", "total", "total_vat")
REQUIRED_FIELDS: tuple[str, ...] = ("issue_date", "total")


def merge_layers(
    layers: Sequence[ReceiptData], *, threshold: float = DEFAULT_CONFIDENCE_THRESHOLD
) -> MergeResult:
    """Merge layer outputs field by field.

    Args:
        layers: Outputs in cascade order.
        threshold: Minimum confidence for a value to be trusted.

    Returns:
        The merged data and the names of conflicting critical fields.
    """
    merged = ReceiptData()
    conflicts: list[str] = []
    for name in ReceiptData.field_names():
        candidates = [value for layer in layers if (value := getattr(layer, name)) is not None]
        if not candidates:
            continue
        trusted = [candidate for candidate in candidates if candidate.confidence >= threshold]
        if name in CRITICAL_FIELDS and len({_comparable(c.value) for c in trusted}) > 1:
            conflicts.append(name)
        chosen = trusted[0] if trusted else max(candidates, key=lambda c: c.confidence)
        merged = replace(merged, **{name: chosen})
    return MergeResult(data=merged, conflicts=tuple(conflicts))


def fields_to_escalate(
    data: ReceiptData, *, threshold: float = DEFAULT_CONFIDENCE_THRESHOLD
) -> tuple[str, ...]:
    """List the fields the next layer should fill or confirm.

    A field escalates when it is required but missing, or present with low confidence.
    Supplier counts as missing when neither NIF nor name is known.

    Args:
        data: Merged data so far.
        threshold: Minimum trusted confidence.

    Returns:
        Field names, in declaration order.
    """
    pending: list[str] = []
    for name in ReceiptData.field_names():
        value: ExtractedField[object] | None = getattr(data, name)
        if (value is not None and value.confidence < threshold) or (
            value is None and name in REQUIRED_FIELDS
        ):
            pending.append(name)
    if data.supplier_nif is None and data.supplier_name is None:
        pending.append("supplier_nif")
    if data.vat_lines is None and data.total_vat is None:
        pending.append("total_vat")
    return tuple(dict.fromkeys(pending))


def _comparable(value: object) -> object:
    if isinstance(value, str):
        return normalize_nif(value)
    if isinstance(value, Decimal):
        return value.normalize()
    return value
