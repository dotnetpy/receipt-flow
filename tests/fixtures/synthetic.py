"""Hypothesis strategies over :mod:`receipt_flow.synthetic`."""

import random
from datetime import date
from decimal import Decimal

from hypothesis import strategies as st

from receipt_flow.synthetic import (
    COMPANY_PREFIXES,
    DEFAULT_RATES,
    SyntheticInvoice,
    make_nif,
    purchase_text,
)

__all__ = ["SyntheticInvoice", "invoices", "make_nif", "nifs", "purchase_text"]


def nifs(prefixes: tuple[str, ...] = COMPANY_PREFIXES) -> st.SearchStrategy[str]:
    """Hypothesis strategy for valid NIFs."""
    return st.builds(
        lambda prefix, seed: make_nif(random.Random(seed), prefix),
        st.sampled_from(prefixes),
        st.integers(min_value=0, max_value=2**32),
    )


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
