"""Portuguese tax number (NIF/NIPC) validation and masking.

A NIF has 9 digits; the last is a mod-11 check digit over the first 8 with weights 9..2.
Only officially assigned prefixes are accepted, which rejects many typos that happen to
pass the checksum.
"""

NIF_LENGTH = 9

# Official prefixes: 1-3 individuals, 45 non-resident individuals, 5 companies, 6 public
# bodies, 70-79 (except 73/76) estates/funds, 8 sole traders (legacy), 90/91 condominiums
# and irregular companies, 98 non-residents, 99 civil companies.
VALID_PREFIXES: frozenset[str] = frozenset(
    {"1", "2", "3", "45", "5", "6", "70", "71", "72", "74", "75", "77", "78", "79"}
    | {"8", "90", "91", "98", "99"}
)

_VISIBLE_DIGITS = 3


def check_digit(first_eight: str) -> int:
    """Compute the mod-11 check digit for the first 8 digits of a NIF.

    Args:
        first_eight: Exactly 8 decimal digits.

    Returns:
        The expected 9th digit.
    """
    total = sum(
        int(digit) * weight for digit, weight in zip(first_eight, range(9, 1, -1), strict=True)
    )
    remainder = total % 11
    return 0 if remainder < 2 else 11 - remainder  # noqa: PLR2004 - mod-11 rule


def normalize_nif(raw: str) -> str:
    """Strip spaces, dots and a ``PT`` country prefix from a NIF as written.

    Args:
        raw: The NIF as found in a document or message.

    Returns:
        The bare digits (not validated).
    """
    cleaned = raw.strip().upper().replace(" ", "").replace(".", "").replace("-", "")
    return cleaned.removeprefix("PT")


def has_valid_prefix(nif: str) -> bool:
    """Tell whether a NIF starts with an officially assigned prefix."""
    return nif[:1] in VALID_PREFIXES or nif[:2] in VALID_PREFIXES


def is_valid_nif(raw: str) -> bool:
    """Validate a Portuguese NIF: length, digits, official prefix and check digit.

    Args:
        raw: The NIF as written; see :func:`normalize_nif`.

    Returns:
        True when the NIF is valid.
    """
    nif = normalize_nif(raw)
    if len(nif) != NIF_LENGTH or not nif.isdigit() or not has_valid_prefix(nif):
        return False
    return check_digit(nif[:8]) == int(nif[8])


def mask_nif(raw: str) -> str:
    """Mask a NIF for logs, keeping only the last 3 characters.

    Args:
        raw: Any NIF-like string.

    Returns:
        E.g. ``******789``.
    """
    nif = normalize_nif(raw)
    hidden = max(len(nif) - _VISIBLE_DIGITS, 0)
    return "*" * hidden + nif[hidden:]
