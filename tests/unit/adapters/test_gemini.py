import json
from datetime import date
from decimal import Decimal

import pytest
from google.genai import errors as genai_errors

from receipt_flow.adapters.gemini import GEMINI_CONFIDENCE, GeminiExtractor
from receipt_flow.domain.models import ExtractedField, ExtractionSource, ReceiptData
from receipt_flow.errors import ExtractionError, QuotaExceededError, TransientError

ALL = ReceiptData.field_names()
ANSWER = {
    "supplier_nif": "PT501234560",
    "supplier_name": " Loja ",
    "buyer_nif": None,
    "document_number": "FS 1/2",
    "issue_date": "2024-06-01",
    "total": "12,30",
    "total_vat": "2.30",
    "vat_lines": [{"base": "10.00", "vat": "2.30", "rate": "23"}],
    "unexpected": "ignored",
}


class FakeGenerate:
    def __init__(self, answer=None, error=None):
        self.answer, self.error, self.calls = answer, error, []

    def __call__(self, contents, config):
        self.calls.append((contents, config))
        if self.error:
            raise self.error
        return self.answer if isinstance(self.answer, str) else json.dumps(self.answer)


def test_maps_answer_with_fixed_confidence():
    generate = FakeGenerate(ANSWER)
    data = GeminiExtractor(generate).complete_document(b"img", "image/jpeg", ReceiptData(), ALL)
    assert data.supplier_nif == ExtractedField(
        "501234560", ExtractionSource.GEMINI, GEMINI_CONFIDENCE
    )
    assert data.supplier_name is not None
    assert data.supplier_name.value == "Loja"
    assert data.buyer_nif is None
    assert data.issue_date is not None
    assert data.issue_date.value == date(2024, 6, 1)
    assert data.total is not None
    assert data.total.value == Decimal("12.30")
    assert data.vat_lines is not None
    assert data.vat_lines.value[0].rate == Decimal(23)
    _contents, config = generate.calls[0]
    assert config.response_mime_type == "application/json"
    assert config.temperature == 0


def test_only_requested_fields_are_kept_and_known_ones_sent():
    generate = FakeGenerate(ANSWER)
    partial = ReceiptData(total=ExtractedField(Decimal("12.30"), ExtractionSource.QR))
    data = GeminiExtractor(generate).complete_text("msg", partial, ["supplier_name"])
    assert data == ReceiptData(
        supplier_name=ExtractedField("Loja", ExtractionSource.GEMINI, GEMINI_CONFIDENCE)
    )
    prompt, message = generate.calls[0][0]
    assert "Fill ONLY these fields: supplier_name" in prompt
    assert '"total": "12.30"' in prompt
    assert message == "Message:\nmsg"


def test_malformed_values_are_dropped():
    answer = ANSWER | {
        "issue_date": "01/06/2024",
        "total": "doze",
        "vat_lines": [{"base": "x", "vat": "1"}],
    }
    data = GeminiExtractor(FakeGenerate(answer)).complete_text("m", ReceiptData(), ALL)
    assert (data.issue_date, data.total, data.vat_lines) == (None, None, None)


def test_invalid_json_is_an_extraction_error():
    with pytest.raises(ExtractionError, match="invalid structure"):
        GeminiExtractor(FakeGenerate("not json")).complete_text("m", ReceiptData(), ALL)


@pytest.mark.parametrize(
    ("code", "error"),
    [(429, QuotaExceededError), (503, TransientError), (400, ExtractionError)],
)
def test_api_errors(code, error):
    api_error = genai_errors.APIError(code, {"error": {"message": "x", "status": "X"}})
    with pytest.raises(error):
        GeminiExtractor(FakeGenerate(error=api_error)).complete_text("m", ReceiptData(), ALL)


def test_from_api_key_builds_without_network():
    assert isinstance(GeminiExtractor.from_api_key("fake-key", "some-model"), GeminiExtractor)


def test_currency_and_supply_type_are_always_kept():
    answer = ANSWER | {"supplier_nif": "IE1234567QH", "currency": "gbp", "supply_type": "services"}
    data = GeminiExtractor(FakeGenerate(answer)).complete_text("m", ReceiptData(), ["total"])
    assert data.supplier_nif is None  # not requested
    assert data.currency is not None
    assert data.currency.value == "GBP"
    assert data.supply_type is not None
    assert data.supply_type.value == "services"


def test_bad_currency_is_dropped():
    data = GeminiExtractor(FakeGenerate(ANSWER | {"currency": "pounds"})).complete_text(
        "m", ReceiptData(), ALL
    )
    assert data.currency is None
