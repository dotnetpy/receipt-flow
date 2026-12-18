"""Money helpers: ``Decimal`` only, 2 decimal places, ``ROUND_HALF_UP``.

Portuguese documents write amounts as ``1.234,56`` while machine payloads (AT QR codes,
APIs) use ``1234.56``; :func:`parse_amount` accepts both so callers never touch ``float``.
"""

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")

_THOUSANDS_DOT = re.compile(r"^\d{1,3}(\.\d{3})+(,\d+)?$")
_THOUSANDS_COMMA = re.compile(r"^\d{1,3}(,\d{3})+\.\d+$")


def quantize(amount: Decimal) -> Decimal:
    """Round an amount to cents with ``ROUND_HALF_UP``.

    Args:
        amount: Any decimal amount.

    Returns:
        The amount rounded to 2 decimal places.
    """
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def parse_amount(text: str) -> Decimal:
    """Parse a euro amount written in Portuguese or machine notation.

    Accepts ``45,90``, ``45.90``, ``1.234,56``, ``1,234.56``, ``1234`` and an optional
    ``€``/``EUR`` marker and surrounding spaces.

    Args:
        text: The amount as written.

    Returns:
        The amount quantized to cents.

    Raises:
        ValueError: If the text is not a non-negative amount.
    """
    cleaned = text.strip().replace("€", "").replace("EUR", "").replace(" ", "").strip()
    if _THOUSANDS_DOT.match(cleaned):
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif _THOUSANDS_COMMA.match(cleaned):
        cleaned = cleaned.replace(",", "")
    else:
        cleaned = cleaned.replace(",", ".")
    if not re.fullmatch(r"\d+(\.\d+)?", cleaned):
        msg = f"not an amount: {text!r}"
        raise ValueError(msg)
    try:
        return quantize(Decimal(cleaned))
    except InvalidOperation as err:  # pragma: no cover - regex above guarantees a number
        msg = f"not an amount: {text!r}"
        raise ValueError(msg) from err
