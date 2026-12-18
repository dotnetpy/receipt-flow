"""Build a draft vendor bill from validated receipt data (brief §8.5).

Taxes come from Odoo but the choice is explicit (:class:`TaxMap`): Portuguese charts hold
several purchase taxes per rate (domestic, intra-EU goods/services, regional), so picking
"the tax with this rate" is ambiguous. Domestic lines map their rate (explicit, or implied
by ``vat / base``; QR codes give rate classes, not rates) to a configured tax. Foreign
suppliers get one line with the reverse-charge (EU) or non-EU tax.
"""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from receipt_flow.domain.models import ReceiptData, SupplyType, VatLine
from receipt_flow.domain.money import quantize
from receipt_flow.domain.validation import supplier_regime
from receipt_flow.domain.vat_id import TaxRegime
from receipt_flow.errors import ConfigError, ValidationError
from receipt_flow.pipeline.records import BillLine, PurchaseTax

RATE_TOLERANCE = Decimal("0.5")  # percentage points, absorbs per-line rounding

_SUPPLY_LABEL = {SupplyType.GOODS: "bens", SupplyType.SERVICES: "serviços"}


@dataclass(frozen=True, slots=True)
class TaxMap:
    """Which Odoo purchase tax to use for each case.

    Attributes:
        domestic: Portuguese rate (percent) → tax id. Mainland, Madeira and Azores rates
            are all distinct (23/13/6, 22/12/5, 16/9/4), plus 0 for exempt lines.
        intra_eu_goods: Reverse-charge tax for goods bought in another EU state.
        intra_eu_services: Reverse-charge tax for services bought in another EU state.
        non_eu: Tax for purchases from outside the EU.
    """

    domestic: dict[Decimal, int] = field(default_factory=dict)
    intra_eu_goods: int | None = None
    intra_eu_services: int | None = None
    non_eu: int | None = None

    @classmethod
    def parse(
        cls,
        domestic: str,
        intra_eu_goods: int | None = None,
        intra_eu_services: int | None = None,
        non_eu: int | None = None,
    ) -> "TaxMap":
        """Build from settings, e.g. ``domestic="23:5,13:6,6:7,0:8"``.

        Raises:
            ConfigError: The domestic mapping is malformed.
        """
        mapping: dict[Decimal, int] = {}
        for item in filter(None, (part.strip() for part in domestic.split(","))):
            rate, sep, tax_id = item.partition(":")
            try:
                if not sep:
                    raise ValueError(item)
                mapping[Decimal(rate)] = int(tax_id)
            except (ValueError, InvalidOperation) as err:
                msg = f"invalid PURCHASE_TAX_MAP entry: {item!r} (expected rate:tax_id)"
                raise ConfigError(msg) from err
        return cls(mapping, intra_eu_goods, intra_eu_services, non_eu)

    @classmethod
    def unambiguous(cls, taxes: Iterable[PurchaseTax]) -> "TaxMap":
        """Fallback when nothing is configured: only rates held by exactly one tax.

        Ambiguous rates are left out on purpose, so those lines fail with
        ``UNKNOWN_VAT_RATE`` instead of being booked with a guessed tax.
        """
        taxes = list(taxes)
        counts = Counter(tax.rate for tax in taxes)
        return cls({tax.rate: tax.tax_id for tax in taxes if counts[tax.rate] == 1})

    @property
    def configured_ids(self) -> set[int]:
        """Every tax id referenced, to check against Odoo."""
        extra = (self.intra_eu_goods, self.intra_eu_services, self.non_eu)
        return set(self.domestic.values()) | {tax for tax in extra if tax is not None}

    def domestic_tax(self, line: VatLine) -> int | None:
        """Tax id for a domestic VAT line, by explicit or implied rate."""
        rate = line.rate if line.rate is not None else implied_rate(line)
        if rate is None:
            return None
        candidates = [r for r in self.domestic if abs(r - rate) <= RATE_TOLERANCE]
        if not candidates:
            return None
        return self.domestic[min(candidates, key=lambda r: abs(r - rate))]


def implied_rate(line: VatLine) -> Decimal | None:
    """Rate implied by a line's amounts, in percent; ``None`` for a zero base."""
    if line.base == 0:
        return None
    return line.vat / line.base * 100


def build_lines(
    data: ReceiptData, taxes: TaxMap, default_supply: SupplyType = SupplyType.GOODS
) -> tuple[BillLine, ...]:
    """Bill lines for validated receipt data.

    Args:
        data: Validated receipt data (amounts in EUR).
        taxes: Tax mapping for this environment.
        default_supply: Goods or services when an intra-EU invoice does not say.

    Returns:
        Bill lines with taxes resolved.

    Raises:
        ValidationError: A rate matches no configured tax, or amounts are missing.
    """
    match supplier_regime(data):
        case TaxRegime.DOMESTIC:
            return _domestic_lines(data, taxes)
        case TaxRegime.INTRA_EU:
            supply = default_supply if data.supply_type is None else data.supply_type.value
            tax = taxes.intra_eu_services if supply is SupplyType.SERVICES else taxes.intra_eu_goods
            return (_foreign_line(data, tax, f"Compra intracomunitária ({_SUPPLY_LABEL[supply]})"),)
        case TaxRegime.NON_EU:
            return (_foreign_line(data, taxes.non_eu, "Compra fora da UE"),)


def _domestic_lines(data: ReceiptData, taxes: TaxMap) -> tuple[BillLine, ...]:
    lines = data.vat_lines.value if data.vat_lines is not None else _lines_from_totals(data)
    built: list[BillLine] = []
    for line in lines:
        if line.base == 0 and line.vat != 0:
            # Stamp duty and similar: a tax without a base; post it as an untaxed line.
            built.append(BillLine(_describe(line), quantize(line.vat)))
            continue
        tax = taxes.domestic_tax(line)
        if tax is None and line.vat != 0:
            msg = f"no purchase tax configured for rate {implied_rate(line)}"
            raise ValidationError(msg)
        built.append(BillLine(_describe(line), quantize(line.base), () if tax is None else (tax,)))
    return tuple(built)


def _foreign_line(data: ReceiptData, tax: int | None, description: str) -> BillLine:
    if data.total is None:
        msg = "foreign bill without a total"
        raise ValidationError(msg)
    if tax is None:
        msg = f"no purchase tax configured for: {description}"
        raise ValidationError(msg)
    return BillLine(description, quantize(data.total.value), (tax,))


def _lines_from_totals(data: ReceiptData) -> tuple[VatLine, ...]:
    if data.total is None or data.total_vat is None:
        msg = "cannot build bill lines without VAT lines or total VAT"
        raise ValidationError(msg)
    base = data.total.value - data.total_vat.value
    return (VatLine(base=base, vat=data.total_vat.value),)


def _describe(line: VatLine) -> str:
    return f"Compra ({line.category})" if line.category else "Compra"
