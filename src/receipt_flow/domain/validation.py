"""Deterministic validation of extracted receipt data (brief §8.4).

These rules never call AI or I/O. VAT rates come from the purchase taxes configured in
Odoo and are passed in; nothing here hardcodes a rate. ``today`` is injected so the
rules stay pure and testable.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from receipt_flow.domain.models import (
    DuplicateKeys,
    ErrorReason,
    ReceiptData,
    ValidationIssue,
    VatLine,
)
from receipt_flow.domain.money import quantize
from receipt_flow.domain.nif import is_valid_nif, normalize_nif
from receipt_flow.domain.policies import MissingBuyerNifPolicy, ProcessingPolicies
from receipt_flow.domain.vat_id import TaxRegime, parse_vat_id

# AT's generic "final consumer" NIF: printed when the buyer gave no NIF.
FINAL_CONSUMER_NIF = "999999990"
BOOKING_CURRENCY = "EUR"


@dataclass(frozen=True, slots=True)
class ValidationSettings:
    """Tunable thresholds for validation.

    Attributes:
        total_tolerance: Accepted gap between ``sum(bases + VAT)`` and the total.
        max_age_days: Oldest accepted document date, counted back from today.
        allowed_vat_rates: Rates (percent) of Odoo purchase taxes; empty skips the check.
    """

    total_tolerance: Decimal = Decimal("0.02")
    max_age_days: int = 365
    allowed_vat_rates: frozenset[Decimal] = frozenset()


def validate_receipt(
    data: ReceiptData,
    *,
    today: date,
    settings: ValidationSettings,
    policies: ProcessingPolicies,
) -> tuple[ValidationIssue, ...]:
    """Check the minimum needed to post a draft bill.

    Args:
        data: Merged extraction result.
        today: Business date (Europe/Lisbon) of the run.
        settings: Thresholds and the allowed VAT rates.
        policies: Client policies (e.g. whether a missing buyer NIF is an error).

    Returns:
        All issues found; empty means the record may be posted.
    """
    return (
        *_check_supplier(data),
        *_check_buyer(data, policies),
        *_check_date(data, today, settings),
        *_check_currency(data),
        *_check_foreign_vat(data),
        *_check_amounts(data, settings),
    )


def supplier_regime(data: ReceiptData) -> TaxRegime:
    """Tax regime from the supplier's VAT id; unknown or name-only suppliers are domestic."""
    if data.supplier_nif is None:
        return TaxRegime.DOMESTIC
    parsed = parse_vat_id(data.supplier_nif.value)
    return TaxRegime.DOMESTIC if parsed is None else parsed.regime


def _check_currency(data: ReceiptData) -> list[ValidationIssue]:
    """Bills are booked in euros; other currencies need the amount paid in EUR."""
    if data.currency is None or data.currency.value.upper() == BOOKING_CURRENCY:
        return []
    return [ValidationIssue(ErrorReason.FOREIGN_CURRENCY, data.currency.value.upper())]


def _check_foreign_vat(data: ReceiptData) -> list[ValidationIssue]:
    """Foreign VAT charged on the invoice is not deductible in Portugal: book it by hand."""
    if supplier_regime(data) is TaxRegime.DOMESTIC:
        return []
    lines = () if data.vat_lines is None else data.vat_lines.value
    charged = any(line.vat > 0 for line in lines) or (
        data.total_vat is not None and data.total_vat.value > 0
    )
    return [ValidationIssue(ErrorReason.FOREIGN_VAT_CHARGED)] if charged else []


def _check_supplier(data: ReceiptData) -> list[ValidationIssue]:
    if data.supplier_nif is not None:
        if parse_vat_id(data.supplier_nif.value) is not None:
            return []
        return [ValidationIssue(ErrorReason.INVALID_SUPPLIER_NIF)]
    if data.supplier_name is None or not data.supplier_name.value.strip():
        return [ValidationIssue(ErrorReason.MISSING_SUPPLIER)]
    return []


def _check_buyer(data: ReceiptData, policies: ProcessingPolicies) -> list[ValidationIssue]:
    buyer = None if data.buyer_nif is None else normalize_nif(data.buyer_nif.value)
    if buyer is None or buyer == FINAL_CONSUMER_NIF:
        if policies.missing_buyer_nif is MissingBuyerNifPolicy.REPORT:
            return [ValidationIssue(ErrorReason.MISSING_BUYER_NIF)]
        return []
    if not is_valid_nif(buyer):
        return [ValidationIssue(ErrorReason.INVALID_BUYER_NIF)]
    return []


def _check_date(
    data: ReceiptData, today: date, settings: ValidationSettings
) -> list[ValidationIssue]:
    if data.issue_date is None:
        return [ValidationIssue(ErrorReason.MISSING_DATE)]
    issued = data.issue_date.value
    if issued > today:
        return [ValidationIssue(ErrorReason.DATE_IN_FUTURE, issued.isoformat())]
    if issued < today - timedelta(days=settings.max_age_days):
        return [ValidationIssue(ErrorReason.DATE_TOO_OLD, issued.isoformat())]
    return []


def _check_amounts(data: ReceiptData, settings: ValidationSettings) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    lines = () if data.vat_lines is None else data.vat_lines.value
    if data.total is None:
        issues.append(ValidationIssue(ErrorReason.MISSING_TOTAL))
    # Reverse-charge and non-EU invoices often print no VAT at all.
    if not lines and data.total_vat is None and supplier_regime(data) is TaxRegime.DOMESTIC:
        issues.append(ValidationIssue(ErrorReason.MISSING_VAT))
    issues.extend(_check_rates(lines, settings.allowed_vat_rates))
    if lines and data.total is not None:
        computed = sum_lines(lines)
        if abs(computed - data.total.value) > settings.total_tolerance:
            detail = f"lines={computed} total={data.total.value}"
            issues.append(ValidationIssue(ErrorReason.TOTALS_MISMATCH, detail))
    if lines and data.total_vat is not None:
        vat_sum = quantize(sum((line.vat for line in lines), Decimal(0)))
        if abs(vat_sum - data.total_vat.value) > settings.total_tolerance:
            detail = f"vat_lines={vat_sum} total_vat={data.total_vat.value}"
            issues.append(ValidationIssue(ErrorReason.TOTALS_MISMATCH, detail))
    return issues


def _check_rates(lines: tuple[VatLine, ...], allowed: frozenset[Decimal]) -> list[ValidationIssue]:
    if not allowed:
        return []
    return [
        ValidationIssue(ErrorReason.UNKNOWN_VAT_RATE, str(line.rate))
        for line in lines
        if line.rate is not None and line.rate not in allowed
    ]


def sum_lines(lines: tuple[VatLine, ...]) -> Decimal:
    """Total of bases plus VAT across lines, rounded to cents.

    Args:
        lines: VAT lines (non-taxable amounts are lines with zero VAT).

    Returns:
        The document total implied by the lines.
    """
    return quantize(sum((line.base + line.vat for line in lines), Decimal(0)))


def duplicate_keys(data: ReceiptData, file_sha256: str | None = None) -> DuplicateKeys:
    """Build the keys used to detect duplicates.

    Args:
        data: Merged extraction result.
        file_sha256: Hash of the original file, when there is one.

    Returns:
        Keys for the file, (supplier NIF, document number) and ATCUD.
    """
    supplier_document = None
    if data.supplier_nif is not None and data.document_number is not None:
        supplier_document = (
            normalize_nif(data.supplier_nif.value),
            data.document_number.value.strip().upper(),
        )
    atcud = None if data.atcud is None else data.atcud.value.strip().upper() or None
    return DuplicateKeys(file_sha256=file_sha256, supplier_document=supplier_document, atcud=atcud)
