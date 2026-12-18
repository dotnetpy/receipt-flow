import random

import pytest
from hypothesis import given
from hypothesis import strategies as st

from receipt_flow.domain.nif import (
    VALID_PREFIXES,
    check_digit,
    is_valid_nif,
    mask_nif,
    normalize_nif,
)
from tests.fixtures.synthetic import make_nif, nifs


@given(nifs(prefixes=tuple(VALID_PREFIXES)))
def test_generated_nifs_are_valid(nif):
    assert is_valid_nif(nif)


@given(nifs(), st.integers(min_value=1, max_value=9))
def test_wrong_check_digit_is_rejected(nif, delta):
    wrong = nif[:8] + str((int(nif[8]) + delta) % 10)
    assert not is_valid_nif(wrong)


@given(nifs(), st.integers(min_value=0, max_value=7))
def test_single_digit_typo_in_body_is_rejected(nif, position):
    # mod 11 with weights 9..2 detects every single-digit substitution in the body,
    # except when the check digit itself would be "10" (mapped to 0).
    digits = list(nif)
    digits[position] = str((int(digits[position]) + 1) % 10)
    typo = "".join(digits)
    if typo[:8] and check_digit(typo[:8]) == int(typo[8]):
        return
    assert not is_valid_nif(typo)


@pytest.mark.parametrize("prefix", ["4", "40", "73", "76", "0"])
def test_unassigned_prefixes_are_rejected(prefix):
    body = (prefix + "1234567")[:8]
    assert not is_valid_nif(body + str(check_digit(body)))


@pytest.mark.parametrize("raw", ["", "12345678", "1234567890", "abcdefghi"])
def test_malformed_nifs_are_rejected(raw):
    assert not is_valid_nif(raw)


def test_normalize_strips_country_prefix_and_separators():
    assert normalize_nif(" pt 501.234.567 ") == "501234567"


def test_check_digit_maps_remainders_zero_and_one_to_zero():
    # Find bodies hitting both edge remainders to pin the rule.
    rng = random.Random(0)
    bodies = (make_nif(rng)[:8] for _ in range(2000))
    remainders = {
        sum(int(d) * w for d, w in zip(body, range(9, 1, -1), strict=True)) % 11: body
        for body in bodies
    }
    assert check_digit(remainders[0]) == 0
    assert check_digit(remainders[1]) == 0


def test_mask_keeps_last_three_digits():
    assert mask_nif("PT501234567") == "******567"
    assert mask_nif("12") == "12"
