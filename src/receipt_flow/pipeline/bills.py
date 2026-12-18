"""Build a draft vendor bill from validated receipt data (brief §8.5).

VAT rates come from Odoo purchase taxes. QR codes carry rate *classes* rather than
rates, so a line's rate is inferred from ``vat / base`` and matched to the closest
configured tax within a tolerance.
"""

from decimal import Decimal

from receipt_flow.domain.models import ReceiptData, VatLine
from receipt_flow.domain.money import quantize
from receipt_flow.errors import ValidationError
from receipt_flow.pipeline.records import BillLine, PurchaseTax

RATE_TOLERANCE = Decimal("0.5")  # percentage points, absorbs per-line rounding


def match_tax(line: VatLine, taxes: list[PurchaseTax]) -> PurchaseTax | None:
    """Find the purchase tax for a VAT line.

    Args:
        line: VAT line; an explicit rate wins over the inferred one.
        taxes: Purchase taxes from Odoo.

    Returns:
        The matching tax, or ``None``.
    """
    rate = line.rate if line.rate is not None else implied_rate(line)
    if rate is None:
        return None
    candidates = [tax for tax in taxes if abs(tax.rate - rate) <= RATE_TOLERANCE]
    return min(candidates, key=lambda tax: abs(tax.rate - rate), default=None)


def implied_rate(line: VatLine) -> Decimal | None:
    """Rate implied by a line's amounts, in percent; ``None`` for a zero base."""
    if line.base == 0:
        return None
    return line.vat / line.base * 100


def build_lines(data: ReceiptData, taxes: list[PurchaseTax]) -> tuple[BillLine, ...]:
    """One bill line per VAT line (or one derived from totals when there are no lines).

    Args:
        data: Validated receipt data.
        taxes: Purchase taxes from Odoo.

    Returns:
        Bill lines with taxes resolved.

    Raises:
        ValidationError: A rate matches no configured tax, or amounts are missing.
    """
    lines = data.vat_lines.value if data.vat_lines is not None else _lines_from_totals(data)
    built: list[BillLine] = []
    for line in lines:
        if line.base == 0 and line.vat != 0:
            # Stamp duty and similar: a tax without a base; post it as an untaxed line.
            built.append(BillLine(_describe(line), quantize(line.vat)))
            continue
        tax = match_tax(line, taxes)
        if tax is None and line.vat != 0:
            msg = f"no purchase tax for rate {implied_rate(line)}"
            raise ValidationError(msg)
        built.append(
            BillLine(_describe(line), quantize(line.base), () if tax is None else (tax.tax_id,))
        )
    return tuple(built)


def _lines_from_totals(data: ReceiptData) -> tuple[VatLine, ...]:
    if data.total is None or data.total_vat is None:
        msg = "cannot build bill lines without VAT lines or total VAT"
        raise ValidationError(msg)
    base = data.total.value - data.total_vat.value
    return (VatLine(base=base, vat=data.total_vat.value),)


def _describe(line: VatLine) -> str:
    return f"Compra ({line.category})" if line.category else "Compra"
