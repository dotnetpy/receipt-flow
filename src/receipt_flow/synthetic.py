"""Synthetic purchase data: valid NIFs, AT QR payloads and purchase messages.

Nothing here is real. Used by tests, by ``receipt-flow run --dry-run`` and by
``scripts/generate_fixtures.py``. Generators take a seeded ``random.Random`` so output
is reproducible.
"""

import random
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from receipt_flow.domain.money import quantize
from receipt_flow.domain.nif import check_digit

COMPANY_PREFIXES = ("5", "6", "90", "99")
DEFAULT_RATES = (Decimal(6), Decimal(13), Decimal(23))
_RATE_CLASS = {Decimal(6): ("3", "4"), Decimal(13): ("5", "6"), Decimal(23): ("7", "8")}


def make_nif(rng: random.Random, prefix: str = "5") -> str:
    """Build a valid NIF with the given prefix."""
    body = prefix + "".join(str(rng.randrange(10)) for _ in range(8 - len(prefix)))
    return body + str(check_digit(body))


@dataclass(frozen=True, slots=True)
class SyntheticInvoice:
    """A fake invoice from which QR payloads and messages are rendered."""

    supplier_nif: str
    buyer_nif: str
    issue_date: date
    document_id: str = "FT A/1"
    atcud: str = "ABCD1234-1"
    bases: dict[Decimal, Decimal] = field(default_factory=lambda: {Decimal(23): Decimal(10)})

    def vat(self, rate: Decimal) -> Decimal:
        """VAT for one rate, rounded to cents."""
        return quantize(self.bases[rate] * rate / 100)

    @property
    def total_vat(self) -> Decimal:
        """Sum of VAT over rates."""
        return sum((self.vat(rate) for rate in self.bases), Decimal(0))

    @property
    def total(self) -> Decimal:
        """Bases plus VAT."""
        return sum(self.bases.values(), Decimal(0)) + self.total_vat

    def qr_payload(self) -> str:
        """Render the AT QR payload for mainland Portugal."""
        parts = [
            f"A:{self.supplier_nif}",
            f"B:{self.buyer_nif}",
            "C:PT",
            "D:FT",
            "E:N",
            f"F:{self.issue_date:%Y%m%d}",
            f"G:{self.document_id}",
            f"H:{self.atcud}",
            "I1:PT",
        ]
        for rate, base in sorted(self.bases.items()):
            base_key, vat_key = _RATE_CLASS[rate]
            parts += [f"I{base_key}:{base:.2f}", f"I{vat_key}:{self.vat(rate):.2f}"]
        parts += [f"N:{self.total_vat:.2f}", f"O:{self.total:.2f}", "Q:abcd", "R:9999"]
        return "*".join(parts)


def purchase_text(item: str, store: str, total: Decimal, nif: str) -> str:
    """Render a message in the style workers send to the group."""
    amount = f"{total:.2f}".replace(".", ",")
    return f"{item}, {store}, {amount}€, NIF {nif}"
