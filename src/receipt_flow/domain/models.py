"""Domain models: extracted receipt data with field-level lineage, states and reasons."""

from dataclasses import dataclass, field, fields
from datetime import date
from decimal import Decimal
from enum import StrEnum


class ExtractionSource(StrEnum):
    """Layer of the extraction cascade that produced a value."""

    QR = "qr"
    DOCINTEL = "docintel"
    GEMINI = "gemini"
    RULES = "rules"


class MessageStatus(StrEnum):
    """Processing state of an ingested Telegram message or record."""

    PENDING = "PENDING"
    RETRY = "RETRY"
    POSTED = "POSTED"
    ERROR = "ERROR"
    IGNORED = "IGNORED"


class ErrorStatus(StrEnum):
    """Lifecycle of a data error reported to the group (brief §8.6)."""

    OPEN = "OPEN"
    RESUBMITTED = "RESUBMITTED"
    RESOLVED = "RESOLVED"
    PROBABLY_RESOLVED = "PROBABLY_RESOLVED"
    IGNORED = "IGNORED"
    RESOLVED_MANUALLY = "RESOLVED_MANUALLY"


class ErrorReason(StrEnum):
    """Why a record could not be posted."""

    UNREADABLE = "unreadable"
    NOT_AN_INVOICE = "not_an_invoice"
    MISSING_SUPPLIER = "missing_supplier"
    INVALID_SUPPLIER_NIF = "invalid_supplier_nif"
    MISSING_BUYER_NIF = "missing_buyer_nif"
    INVALID_BUYER_NIF = "invalid_buyer_nif"
    MISSING_DATE = "missing_date"
    DATE_IN_FUTURE = "date_in_future"
    DATE_TOO_OLD = "date_too_old"
    MISSING_TOTAL = "missing_total"
    MISSING_VAT = "missing_vat"
    UNKNOWN_VAT_RATE = "unknown_vat_rate"
    TOTALS_MISMATCH = "totals_mismatch"
    CONFLICTING_VALUES = "conflicting_values"
    DUPLICATE = "duplicate"
    TEXT_ONLY = "text_only"
    PROCESSING_FAILED = "processing_failed"
    FOREIGN_CURRENCY = "foreign_currency"
    FOREIGN_VAT_CHARGED = "foreign_vat_charged"
    UNSUPPORTED_FILE = "unsupported_file"


class SupplyType(StrEnum):
    """Goods or services: picks the intra-EU reverse-charge tax."""

    GOODS = "goods"
    SERVICES = "services"


class DocumentKind(StrEnum):
    """Classification of an incoming record (brief §8.2)."""

    DOCUMENT = "document"
    PURCHASE_TEXT = "purchase_text"
    IRRELEVANT = "irrelevant"


@dataclass(frozen=True, slots=True)
class ExtractedField[T]:
    """One extracted value with its lineage.

    Attributes:
        value: The normalized value.
        source: Cascade layer that produced it.
        confidence: 0.0-1.0; deterministic sources (QR, rules on valid checksums) use 1.0.
    """

    value: T
    source: ExtractionSource
    confidence: float = 1.0

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            msg = f"confidence out of range: {self.confidence}"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class VatLine:
    """Taxable base and VAT for one rate.

    Attributes:
        base: Taxable amount.
        vat: VAT amount.
        rate: Rate in percent (e.g. ``Decimal("23")``) when known; QR codes give rate
            categories, not rates, so this may be ``None`` until mapped to Odoo taxes.
        category: Free label of the rate class (e.g. ``PT:normal``) for traceability.
    """

    base: Decimal
    vat: Decimal
    rate: Decimal | None = None
    category: str = ""


@dataclass(frozen=True, slots=True)
class ReceiptData:
    """Everything the cascade knows about one purchase document.

    Every attribute is optional: layers fill what they can and :mod:`merge` combines them.
    ``supplier_nif`` holds a bare Portuguese NIF or a foreign VAT id with its country
    prefix (see :mod:`receipt_flow.domain.vat_id`). ``currency`` is an ISO 4217 code.
    """

    supplier_nif: ExtractedField[str] | None = None
    supplier_name: ExtractedField[str] | None = None
    buyer_nif: ExtractedField[str] | None = None
    document_type: ExtractedField[str] | None = None
    document_number: ExtractedField[str] | None = None
    atcud: ExtractedField[str] | None = None
    issue_date: ExtractedField[date] | None = None
    vat_lines: ExtractedField[tuple[VatLine, ...]] | None = None
    total_vat: ExtractedField[Decimal] | None = None
    total: ExtractedField[Decimal] | None = None
    project_site: ExtractedField[str] | None = None
    currency: ExtractedField[str] | None = None
    supply_type: ExtractedField[SupplyType] | None = None

    @classmethod
    def field_names(cls) -> tuple[str, ...]:
        """Names of all extractable fields, in declaration order."""
        return tuple(f.name for f in fields(cls))


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    """A broken business rule, with an optional technical detail (never user-facing)."""

    reason: ErrorReason
    detail: str = ""


@dataclass(frozen=True, slots=True)
class DuplicateKeys:
    """Keys used to detect a document posted twice (brief §8.4)."""

    file_sha256: str | None = None
    supplier_document: tuple[str, str] | None = None
    atcud: str | None = None

    def matches(self, other: "DuplicateKeys") -> bool:
        """Tell whether any non-empty key is shared with ``other``."""
        pairs = (
            (self.file_sha256, other.file_sha256),
            (self.supplier_document, other.supplier_document),
            (self.atcud, other.atcud),
        )
        return any(mine is not None and mine == theirs for mine, theirs in pairs)


@dataclass(frozen=True, slots=True)
class MergeResult:
    """Outcome of merging several layers' :class:`ReceiptData`."""

    data: ReceiptData
    conflicts: tuple[str, ...] = field(default=())
