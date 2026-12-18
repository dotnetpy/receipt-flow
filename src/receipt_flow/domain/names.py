"""Supplier names read from documents.

Invoices issued on the tax authority's portal (faturas-recibo "Portal das Finanças") carry
the authority's logo, which OCR and LLMs often read as the issuer. The issuer is the
person or company identified by the supplier NIF, never the authority itself.
"""

import re

_TAX_AUTHORITY = re.compile(
    r"autoridade\s+tribut|portal\s+das\s+finan|^\s*AT\s*$|^\s*AT\s+-", re.IGNORECASE
)
MIN_NAME_LENGTH = 2


def clean_supplier_name(raw: str | None) -> str | None:
    """Collapse whitespace; drop names that are really the tax authority's logo.

    Args:
        raw: Name as read (may contain line breaks).

    Returns:
        The cleaned name, or ``None`` when it is empty or not a supplier.
    """
    if raw is None:
        return None
    name = " ".join(raw.split())
    if len(name) < MIN_NAME_LENGTH or _TAX_AUTHORITY.search(name):
        return None
    return name
