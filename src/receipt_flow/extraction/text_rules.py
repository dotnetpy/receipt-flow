"""Rule-based extraction from free-text purchase messages (brief §8.3, text branch).

Targets short messages such as ``10 sacos cimento, Leroy, 45,90€, NIF 5xxxxxxxx``.
Confidences are deliberately modest where the text is ambiguous, so the cascade
escalates those fields to Gemini instead of guessing.
"""

import re
from datetime import date, timedelta
from decimal import Decimal

from receipt_flow.domain.models import ExtractedField, ExtractionSource, ReceiptData
from receipt_flow.domain.money import parse_amount
from receipt_flow.domain.nif import is_valid_nif, normalize_nif

CONFIDENT = 1.0
LIKELY = 0.9
DOUBTFUL = 0.6
# No date in the text: the message date is the best evidence, and usually right.
MESSAGE_DATE_CONFIDENCE = 0.8
MAX_STORE_WORDS = 4

_NIF = re.compile(r"(?<![\d])(?:PT\s?)?(\d{3}[ .]?\d{3}[ .]?\d{3})(?![\d])", re.IGNORECASE)
_NIF_KEYWORD = re.compile(r"\b(?:NIF|NIPC|contribuinte)\b", re.IGNORECASE)
_AMOUNT = r"\d{1,3}(?:[.\s]\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?"
_EURO = re.compile(
    rf"(?:€\s*(?P<pre>{_AMOUNT}))|(?:(?P<post>{_AMOUNT})\s*(?:€|EUR\b|euros?\b))",
    re.IGNORECASE,
)
_TOTAL_KEYWORD = re.compile(r"\btotal\b", re.IGNORECASE)
_DATE = re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4}|\d{2})\b")
_RELATIVE = {"hoje": 0, "ontem": 1, "anteontem": 2}
_NOT_STORE = re.compile(r"\b(?:nif|nipc|total|iva|fatura|factura|recibo)\b", re.IGNORECASE)
_LETTERS_ONLY = re.compile(r"[^\W\d_]+(?:[ '&.-][^\W\d_]+)*")


def looks_like_purchase(text: str) -> bool:
    """Tell whether a message plausibly reports a purchase (an amount or a valid NIF).

    Args:
        text: Message text.

    Returns:
        True when the message should go through extraction rather than be ignored.
    """
    return bool(_EURO.search(text)) or bool(_valid_nifs(text))


def extract_from_text(text: str, *, message_date: date) -> ReceiptData:
    """Extract what the rules can from a purchase message.

    Args:
        text: Message text.
        message_date: Business date (Europe/Lisbon) the message was sent; anchors
            relative words (``hoje``, ``ontem``) and is the fallback document date.

    Returns:
        Receipt data with ``source=rules``.
    """
    return ReceiptData(
        supplier_nif=_extract_nif(text),
        supplier_name=_extract_store(text),
        issue_date=_extract_date(text, message_date),
        total=_extract_total(text),
    )


def _valid_nifs(text: str) -> list[str]:
    found = (normalize_nif(match.group(1)) for match in _NIF.finditer(text))
    return list(dict.fromkeys(nif for nif in found if is_valid_nif(nif)))


def _extract_nif(text: str) -> ExtractedField[str] | None:
    nifs = _valid_nifs(text)
    if not nifs:
        return None
    if len(nifs) > 1:
        confidence = DOUBTFUL
    elif _NIF_KEYWORD.search(text):
        confidence = CONFIDENT
    else:
        confidence = LIKELY
    return ExtractedField(nifs[0], ExtractionSource.RULES, confidence)


def _extract_total(text: str) -> ExtractedField[Decimal] | None:
    amounts = [
        parse_amount(match.group("pre") or match.group("post")) for match in _EURO.finditer(text)
    ]
    if not amounts:
        return None
    if len(amounts) == 1:
        return ExtractedField(amounts[0], ExtractionSource.RULES, LIKELY)
    confidence = LIKELY if _TOTAL_KEYWORD.search(text) else DOUBTFUL
    return ExtractedField(max(amounts), ExtractionSource.RULES, confidence)


def _extract_date(text: str, message_date: date) -> ExtractedField[date]:
    for match in _DATE.finditer(text):
        day, month, year = (int(part) for part in match.groups())
        if year < 100:  # noqa: PLR2004 - two-digit year
            year += 2000
        try:
            return ExtractedField(date(year, month, day), ExtractionSource.RULES, LIKELY)
        except ValueError:
            continue
    lowered = text.lower()
    for word, days_back in _RELATIVE.items():
        if re.search(rf"\b{word}\b", lowered):
            found = message_date - timedelta(days=days_back)
            return ExtractedField(found, ExtractionSource.RULES, LIKELY)
    return ExtractedField(message_date, ExtractionSource.RULES, MESSAGE_DATE_CONFIDENCE)


def _extract_store(text: str) -> ExtractedField[str] | None:
    segments = [segment.strip() for segment in re.split(r"[,;\n]", text)]
    for segment in segments[1:]:
        if (
            _LETTERS_ONLY.fullmatch(segment)
            and len(segment.split()) <= MAX_STORE_WORDS
            and not _NOT_STORE.search(segment)
            and segment.lower() not in _RELATIVE
        ):
            return ExtractedField(segment, ExtractionSource.RULES, DOUBTFUL)
    return None
