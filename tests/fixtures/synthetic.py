"""Synthetic data: valid NIFs, AT QR payloads and purchase messages.

Nothing here is real. Generators are seeded or driven by hypothesis so tests are
reproducible; Phase 2's dry run reuses them as fixtures.
"""

import random
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from hypothesis import strategies as st

from receipt_flow.domain.money import quantize
from receipt_flow.domain.nif import check_digit

COMPANY_PREFIXES = ("5", "6", "90", "99")
DEFAULT_RATES = (Decimal(6), Decimal(13), Decimal(23))
_RATE_CLASS = {Decimal(6): ("3", "4"), Decimal(13): ("5", "6"), Decimal(23): ("7", "8")}


def make_nif(rng: random.Random, prefix: str = "5") -> str:
    """Build a valid NIF with the given prefix."""
    body = prefix + "".join(str(rng.randrange(10)) for _ in range(8 - len(prefix)))
    return body + str(check_digit(body))


def nifs(prefixes: tuple[str, ...] = COMPANY_PREFIXES) -> st.SearchStrategy[str]:
    """Hypothesis strategy for valid NIFs."""
    return st.builds(
        lambda prefix, seed: make_nif(random.Random(seed), prefix),
        st.sampled_from(prefixes),
        st.integers(min_value=0, max_value=2**32),
    )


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


def invoices() -> st.SearchStrategy[SyntheticInvoice]:
    """Hypothesis strategy for consistent synthetic invoices."""
    amounts = st.decimals(min_value=Decimal("0.01"), max_value=Decimal(100000), places=2)
    return st.builds(
        SyntheticInvoice,
        supplier_nif=nifs(),
        buyer_nif=nifs(),
        issue_date=st.dates(min_value=date(2021, 1, 1), max_value=date(2030, 12, 31)),
        bases=st.dictionaries(st.sampled_from(DEFAULT_RATES), amounts, min_size=1),
    )


def purchase_text(item: str, store: str, total: Decimal, nif: str) -> str:
    """Render a message in the style workers send to the group."""
    amount = f"{total:.2f}".replace(".", ",")
    return f"{item}, {store}, {amount}€, NIF {nif}"
