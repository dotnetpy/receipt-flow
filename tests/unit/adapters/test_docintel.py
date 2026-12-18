import json
from datetime import date
from decimal import Decimal

import httpx
import pytest
import respx

from receipt_flow.adapters.docintel import DocumentIntelligenceAnalyzer, map_result
from receipt_flow.domain.models import ExtractionSource, ReceiptData
from receipt_flow.errors import ExtractionError, QuotaExceededError, TransientError

ENDPOINT = "https://docintel.example.invalid"
RESULT_URL = f"{ENDPOINT}/documentintelligence/documentModels/prebuilt-receipt/analyzeResults/1"


def currency(amount, confidence=0.9):
    return {"type": "currency", "valueCurrency": {"amount": amount}, "confidence": confidence}


INVOICE_RESULT = {
    "documents": [
        {
            "fields": {
                "VendorName": {"valueString": "Loja Exemplo", "confidence": 0.95},
                "VendorTaxId": {"valueString": "PT 501 234 560", "confidence": 0.92},
                "CustomerTaxId": {"content": "12345", "confidence": 0.9},
                "InvoiceId": {"valueString": "FT A/1", "confidence": 0.9},
                "InvoiceDate": {"valueDate": "2024-06-01", "confidence": 0.97},
                "InvoiceTotal": currency(12.3),
                "TotalTax": {"valueNumber": 2.3, "confidence": 0.8},
                "TaxDetails": {
                    "valueArray": [
                        {
                            "valueObject": {
                                "NetAmount": currency(10),
                                "Amount": currency(2.3),
                                "Rate": {"valueString": "23%"},
                            },
                            "confidence": 0.85,
                        }
                    ]
                },
            }
        }
    ]
}


def analyzer() -> DocumentIntelligenceAnalyzer:
    return DocumentIntelligenceAnalyzer(
        endpoint=ENDPOINT + "/", key="k", client=httpx.Client(), sleep=lambda _: None
    )


def test_maps_invoice_fields_with_confidence():
    data = map_result(INVOICE_RESULT)
    assert data.supplier_name is not None
    assert (data.supplier_name.value, data.supplier_name.source) == (
        "Loja Exemplo",
        ExtractionSource.DOCINTEL,
    )
    assert data.supplier_nif is not None
    assert (data.supplier_nif.value, data.supplier_nif.confidence) == ("501234560", 0.92)
    assert data.buyer_nif is None  # not a 9-digit NIF
    assert data.issue_date is not None
    assert data.issue_date.value == date(2024, 6, 1)
    assert data.total is not None
    assert data.total.value == Decimal("12.30")
    assert data.total_vat is not None
    assert data.total_vat.value == Decimal("2.30")
    assert data.vat_lines is not None
    (line,) = data.vat_lines.value
    assert (line.base, line.vat, line.rate, data.vat_lines.confidence) == (
        Decimal("10.00"), Decimal("2.30"), Decimal(23), 0.85,
    )  # fmt: skip


@pytest.mark.parametrize(
    ("rate", "expected"),
    [
        ({"valueNumber": 0.23}, Decimal("23.00")),
        ({"valueNumber": 6}, Decimal(6)),
        ({"valueString": "x"}, None),
    ],
)
def test_rate_formats(rate, expected):
    result = json.loads(json.dumps(INVOICE_RESULT))
    result["documents"][0]["fields"]["TaxDetails"]["valueArray"][0]["valueObject"]["Rate"] = rate
    data = map_result(result)
    assert data.vat_lines is not None
    assert data.vat_lines.value[0].rate == expected


def test_incomplete_tax_details_are_dropped_and_bad_values_skipped():
    result = json.loads(json.dumps(INVOICE_RESULT))
    fields = result["documents"][0]["fields"]
    del fields["TaxDetails"]["valueArray"][0]["valueObject"]["Amount"]
    fields["InvoiceDate"] = {"confidence": 0.5}
    fields["InvoiceTotal"] = {"valueNumber": "abc"}
    fields["TotalTax"] = {"confidence": 0.1}
    data = map_result(result)
    assert (data.vat_lines, data.issue_date, data.total, data.total_vat) == (None, None, None, None)


def test_empty_result():
    assert map_result({}) == ReceiptData()


@respx.mock
def test_analyze_image_uses_receipt_model_and_polls():
    start = respx.post(
        f"{ENDPOINT}/documentintelligence/documentModels/prebuilt-receipt:analyze"
    ).mock(return_value=httpx.Response(202, headers={"Operation-Location": RESULT_URL}))
    respx.get(RESULT_URL).mock(
        side_effect=[
            httpx.Response(200, json={"status": "running"}),
            httpx.Response(200, json={"status": "succeeded", "analyzeResult": INVOICE_RESULT}),
        ]
    )
    data = analyzer().analyze(b"img", "image/jpeg")
    assert data.total is not None
    request = start.calls.last.request
    assert request.url.params["api-version"] == "2024-11-30"
    assert request.url.params["pages"] == "1-2"
    assert request.headers["Ocp-Apim-Subscription-Key"] == "k"
    assert json.loads(request.content) == {"base64Source": "aW1n"}


@respx.mock
def test_pdf_uses_invoice_model():
    route = respx.post(
        f"{ENDPOINT}/documentintelligence/documentModels/prebuilt-invoice:analyze"
    ).mock(return_value=httpx.Response(202, headers={"Operation-Location": RESULT_URL}))
    respx.get(RESULT_URL).mock(return_value=httpx.Response(200, json={"status": "succeeded"}))
    assert analyzer().analyze(b"%PDF", "application/pdf") == ReceiptData()
    assert route.called


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(429), QuotaExceededError),
        (httpx.Response(403, text="Out of call volume quota"), QuotaExceededError),
        (httpx.Response(503), TransientError),
        (httpx.Response(400), ExtractionError),
    ],
)
@respx.mock
def test_start_errors(response, error):
    respx.post(url__regex=r".*:analyze").mock(return_value=response)
    with pytest.raises(error):
        analyzer().analyze(b"img", "image/png")


@respx.mock
def test_network_error_is_transient():
    respx.post(url__regex=r".*:analyze").mock(side_effect=httpx.ConnectError("x"))
    with pytest.raises(TransientError):
        analyzer().analyze(b"img", "image/png")


@respx.mock
def test_failed_analysis():
    respx.post(url__regex=r".*:analyze").mock(
        return_value=httpx.Response(202, headers={"Operation-Location": RESULT_URL})
    )
    respx.get(RESULT_URL).mock(return_value=httpx.Response(200, json={"status": "failed"}))
    with pytest.raises(ExtractionError, match="failed"):
        analyzer().analyze(b"img", "image/png")


@respx.mock
def test_poll_timeout(monkeypatch):
    monkeypatch.setattr("receipt_flow.adapters.docintel.MAX_POLLS", 2)
    respx.post(url__regex=r".*:analyze").mock(
        return_value=httpx.Response(202, headers={"Operation-Location": RESULT_URL})
    )
    respx.get(RESULT_URL).mock(return_value=httpx.Response(200, json={"status": "running"}))
    with pytest.raises(TransientError, match="timed out"):
        analyzer().analyze(b"img", "image/png")


def test_currency_and_foreign_vat_id():
    result = json.loads(json.dumps(INVOICE_RESULT))
    fields = result["documents"][0]["fields"]
    fields["VendorTaxId"] = {"valueString": "GB 123 4567 89", "confidence": 0.9}
    fields["InvoiceTotal"] = {
        "valueCurrency": {"amount": 45, "currencyCode": "gbp"},
        "confidence": 0.8,
    }
    data = map_result(result)
    assert data.supplier_nif is not None
    assert data.supplier_nif.value == "GB123456789"
    assert data.currency is not None
    assert (data.currency.value, data.currency.confidence) == ("GBP", 0.8)
