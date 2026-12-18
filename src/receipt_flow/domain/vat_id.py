"""VAT identification numbers: Portuguese NIF and foreign VAT ids.

Portuguese NIFs are stored bare (``501234560``), as everywhere else in the code; foreign ids
keep their country prefix (``IE1234567QH``), which is also how Odoo stores them. EU formats
follow the VIES specification; other countries are accepted on shape only (prefix plus
alphanumerics), since there is no common checksum.
"""

import re
from dataclasses import dataclass
from enum import StrEnum

from receipt_flow.domain.nif import is_valid_nif, normalize_nif

# Greece uses EL in VAT ids; XI is Northern Ireland (EU rules for goods).
EU_COUNTRIES: frozenset[str] = frozenset(
    [
        "AT",
        "BE",
        "BG",
        "CY",
        "CZ",
        "DE",
        "DK",
        "EE",
        "EL",
        "ES",
        "FI",
        "FR",
        "HR",
        "HU",
        "IE",
        "IT",
        "LT",
        "LU",
        "LV",
        "MT",
        "NL",
        "PL",
        "PT",
        "RO",
        "SE",
        "SI",
        "SK",
        "XI",
    ]
)

_EU_FORMATS: dict[str, str] = {
    "AT": r"U\d{8}",
    "BE": r"[01]\d{9}",
    "BG": r"\d{9,10}",
    "CY": r"\d{8}[A-Z]",
    "CZ": r"\d{8,10}",
    "DE": r"\d{9}",
    "DK": r"\d{8}",
    "EE": r"\d{9}",
    "EL": r"\d{9}",
    "ES": r"[A-Z0-9]\d{7}[A-Z0-9]",
    "FI": r"\d{8}",
    "FR": r"[A-HJ-NP-Z0-9]{2}\d{9}",
    "HR": r"\d{11}",
    "HU": r"\d{8}",
    "IE": r"\d{7}[A-W][A-I]?|\d[A-Z+*]\d{5}[A-W]",
    "IT": r"\d{11}",
    "LT": r"\d{9}|\d{12}",
    "LU": r"\d{8}",
    "LV": r"\d{11}",
    "MT": r"\d{8}",
    "NL": r"\d{9}B\d{2}",
    "PL": r"\d{10}",
    "RO": r"\d{2,10}",
    "SE": r"\d{12}",
    "SI": r"\d{8}",
    "SK": r"\d{10}",
    "XI": r"\d{9}|\d{12}|GD\d{3}|HA\d{3}",
}
_OTHER_FORMATS: dict[str, str] = {
    "GB": r"\d{9}|\d{12}|GD\d{3}|HA\d{3}",
    "CH": r"E\d{9}(MWST|TVA|IVA)?",
    "NO": r"\d{9}(MVA)?",
}
_GENERIC = re.compile(r"[A-Z]{2}[A-Z0-9]{4,14}")


class TaxRegime(StrEnum):
    """Where the supplier is, which decides the purchase tax treatment."""

    DOMESTIC = "domestic"  # Portugal
    INTRA_EU = "intra_eu"  # another EU member state (reverse charge)
    NON_EU = "non_eu"


@dataclass(frozen=True, slots=True)
class VatId:
    """A parsed VAT id."""

    country: str
    number: str

    @property
    def canonical(self) -> str:
        """Bare NIF for Portugal, ``CC`` + number otherwise."""
        return self.number if self.country == "PT" else f"{self.country}{self.number}"

    @property
    def regime(self) -> TaxRegime:
        """Tax regime implied by the supplier's country."""
        if self.country == "PT":
            return TaxRegime.DOMESTIC
        return TaxRegime.INTRA_EU if self.country in EU_COUNTRIES else TaxRegime.NON_EU


def parse_vat_id(raw: str) -> VatId | None:
    """Parse and validate a NIF or foreign VAT id.

    A bare 9-digit number is read as a Portuguese NIF. ``GR`` is accepted for Greece and
    stored as ``EL``.

    Args:
        raw: The id as written (spaces, dots and dashes are ignored).

    Returns:
        The id, or ``None`` when it is not valid.
    """
    cleaned = re.sub(r"[\s.\-/]", "", raw.upper())
    if cleaned.isdigit() or cleaned.startswith("PT"):
        nif = normalize_nif(cleaned)
        return VatId("PT", nif) if is_valid_nif(nif) else None
    country, number = cleaned[:2], cleaned[2:]
    if country == "GR":
        country = "EL"
    pattern = _EU_FORMATS.get(country) or _OTHER_FORMATS.get(country)
    if pattern is not None:
        return VatId(country, number) if re.fullmatch(pattern, number) else None
    return VatId(country, number) if _GENERIC.fullmatch(cleaned) else None


def canonical_vat(raw: str) -> str | None:
    """Canonical form of a valid id (see :attr:`VatId.canonical`), else ``None``."""
    parsed = parse_vat_id(raw)
    return None if parsed is None else parsed.canonical
