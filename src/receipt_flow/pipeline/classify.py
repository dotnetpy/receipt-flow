"""Classify a message group (brief §8.2)."""

from receipt_flow.domain.models import DocumentKind
from receipt_flow.extraction.text_rules import looks_like_purchase
from receipt_flow.pipeline.grouping import MessageGroup

SUPPORTED_MIME_PREFIXES = ("image/", "application/pdf")


def classify(group: MessageGroup) -> DocumentKind:
    """Decide whether a group is a document, a purchase text or irrelevant.

    Args:
        group: Messages processed together.

    Returns:
        ``DOCUMENT`` for images/PDFs, ``PURCHASE_TEXT`` for texts that mention an amount
        or a valid NIF, else ``IRRELEVANT`` (ignored and kept out of error reports).
    """
    file_message = group.file_message
    if file_message is not None and (file_message.mime_type or "").startswith(
        SUPPORTED_MIME_PREFIXES
    ):
        return DocumentKind.DOCUMENT
    if looks_like_purchase(group.text):
        return DocumentKind.PURCHASE_TEXT
    return DocumentKind.IRRELEVANT
