"""Parser for the Portuguese Tax Authority (AT) invoice QR code payload.

Spec: Portaria 195/2020, "Especificações Técnicas Código QR" (Portal das Finanças). The
payload is ``KEY:value`` pairs joined by ``*``, for example
``A:500000000*B:999999990*C:PT*D:FS*E:N*F:20240131*G:FS 1/1*H:ABCD-1*I1:PT``
``*I7:10.00*I8:2.30*N:2.30*O:12.30*Q:abcd*R:0000``.

This module only parses text; decoding the QR image belongs to an adapter. QR values are
deterministic, so every field is emitted with ``confidence=1.0``.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from types import MappingProxyType

from receipt_flow.domain.models import ExtractedField, ExtractionSource, ReceiptData, VatLine
from receipt_flow.domain.money import parse_amount
from receipt_flow.errors import QrPayloadError

REQUIRED_KEYS: tuple[str, ...] = ("A", "B", "D", "F", "G", "H", "N", "O")

# Tax region blocks: prefix letter -> (region field, exempt base, [(category, base, vat)]).
_REGION_PREFIXES = ("I", "J", "K")
_RATE_CLASSES: tuple[tuple[str, str, str], ...] = (
    ("reduced", "3", "4"),
    ("intermediate", "5", "6"),
    ("normal", "7", "8"),
)
NO_TAX_REGION = "0"


@dataclass(frozen=True, slots=True)
class AtQrPayload:
    """Parsed AT QR code.

    Attributes:
        fields: Raw ``key -> value`` pairs, read-only.
        vat_lines: One line per tax region and rate class, plus exempt, non-taxable
            (``L``, zero VAT) and stamp duty (``M``, zero base) amounts.
    """

    fields: MappingProxyType[str, str]
    vat_lines: tuple[VatLine, ...]

    @property
    def issuer_nif(self) -> str:
        """Supplier NIF (field ``A``)."""
        return self.fields["A"]

    @property
    def buyer_nif(self) -> str:
        """Buyer NIF (field ``B``)."""
        return self.fields["B"]

    @property
    def document_type(self) -> str:
        """Document type such as ``FT``, ``FS`` or ``FR`` (field ``D``)."""
        return self.fields["D"]

    @property
    def document_id(self) -> str:
        """Unique document identifier (field ``G``)."""
        return self.fields["G"]

    @property
    def atcud(self) -> str:
        """ATCUD code (field ``H``)."""
        return self.fields["H"]

    @property
    def issue_date(self) -> date:
        """Document date (field ``F``, ``YYYYMMDD``)."""
        return _parse_date(self.fields["F"])

    @property
    def total_vat(self) -> Decimal:
        """Total tax (field ``N``)."""
        return parse_amount(self.fields["N"])

    @property
    def total(self) -> Decimal:
        """Document total including taxes (field ``O``)."""
        return parse_amount(self.fields["O"])


def parse_qr_payload(payload: str) -> AtQrPayload:
    """Parse an AT QR payload.

    Args:
        payload: Decoded QR text.

    Returns:
        The parsed payload.

    Raises:
        QrPayloadError: If the payload is malformed, misses a mandatory field, or holds an
            invalid date or amount.
    """
    pairs: dict[str, str] = {}
    for chunk in payload.strip().split("*"):
        key, sep, value = chunk.partition(":")
        if not sep or not key:
            msg = f"malformed QR chunk: {chunk[:20]!r}"
            raise QrPayloadError(msg)
        pairs[key.strip()] = value.strip()
    missing = [key for key in REQUIRED_KEYS if not pairs.get(key)]
    if missing:
        msg = f"QR payload missing fields: {', '.join(missing)}"
        raise QrPayloadError(msg)
    try:
        _parse_date(pairs["F"])
        lines = _vat_lines(pairs)
        parse_amount(pairs["N"])
        parse_amount(pairs["O"])
    except ValueError as err:
        msg = f"invalid QR value: {err}"
        raise QrPayloadError(msg) from err
    return AtQrPayload(fields=MappingProxyType(pairs), vat_lines=lines)


def qr_to_receipt(qr: AtQrPayload) -> ReceiptData:
    """Convert a parsed QR into cascade output with ``source=qr``.

    Args:
        qr: A parsed payload.

    Returns:
        Receipt data; supplier name is never present in the QR.
    """
    source = ExtractionSource.QR
    return ReceiptData(
        supplier_nif=ExtractedField(qr.issuer_nif, source),
        buyer_nif=ExtractedField(qr.buyer_nif, source),
        document_type=ExtractedField(qr.document_type, source),
        document_number=ExtractedField(qr.document_id, source),
        atcud=ExtractedField(qr.atcud, source),
        issue_date=ExtractedField(qr.issue_date, source),
        vat_lines=ExtractedField(qr.vat_lines, source),
        total_vat=ExtractedField(qr.total_vat, source),
        total=ExtractedField(qr.total, source),
        currency=ExtractedField("EUR", source),
    )


def _parse_date(text: str) -> date:
    try:
        return datetime.strptime(text, "%Y%m%d").date()  # noqa: DTZ007 - a calendar date, no time
    except ValueError as err:
        msg = f"not a YYYYMMDD date: {text!r}"
        raise ValueError(msg) from err


def _vat_lines(pairs: dict[str, str]) -> tuple[VatLine, ...]:
    lines: list[VatLine] = []
    for prefix in _REGION_PREFIXES:
        region = pairs.get(f"{prefix}1")
        if not region or region == NO_TAX_REGION:
            continue
        exempt = pairs.get(f"{prefix}2")
        if exempt:
            lines.append(VatLine(parse_amount(exempt), Decimal(0), category=f"{region}:exempt"))
        for name, base_key, vat_key in _RATE_CLASSES:
            base = pairs.get(f"{prefix}{base_key}")
            vat = pairs.get(f"{prefix}{vat_key}")
            if base or vat:
                lines.append(
                    VatLine(
                        parse_amount(base or "0"),
                        parse_amount(vat or "0"),
                        category=f"{region}:{name}",
                    )
                )
    if pairs.get("L"):
        lines.append(VatLine(parse_amount(pairs["L"]), Decimal(0), category="non_taxable"))
    if pairs.get("M"):
        # Stamp duty is a tax: the spec counts it in N (total tax) and O (total).
        lines.append(VatLine(Decimal(0), parse_amount(pairs["M"]), category="stamp_duty"))
    return tuple(lines)
