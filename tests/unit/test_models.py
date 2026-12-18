import pytest

from receipt_flow.domain.models import DuplicateKeys, ExtractedField, ExtractionSource


@pytest.mark.parametrize("confidence", [-0.1, 1.1])
def test_extracted_field_rejects_out_of_range_confidence(confidence):
    with pytest.raises(ValueError, match="confidence"):
        ExtractedField("x", ExtractionSource.RULES, confidence)


@pytest.mark.parametrize(
    ("other", "expected"),
    [
        (DuplicateKeys(file_sha256="h1"), True),
        (DuplicateKeys(supplier_document=("501234567", "FT A/1")), True),
        (DuplicateKeys(atcud="ABC-1"), True),
        (DuplicateKeys(file_sha256="h2", atcud="ABC-2"), False),
        (DuplicateKeys(), False),
    ],
)
def test_duplicate_keys_match_on_any_shared_key(other, expected):
    mine = DuplicateKeys("h1", ("501234567", "FT A/1"), "ABC-1")
    assert mine.matches(other) is expected


def test_empty_keys_never_match_each_other():
    assert not DuplicateKeys().matches(DuplicateKeys())
