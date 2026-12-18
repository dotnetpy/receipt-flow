"""Azure AI Document Intelligence (REST, API 2024-11-30 GA) — the OCR layer.

PDFs go to ``prebuilt-invoice`` and images to ``prebuilt-receipt`` (photos of till
receipts are the common case). The F0 tier analyses only the first 2 pages and has a
monthly page quota; 429 and quota 403 responses raise :class:`QuotaExceededError` so
the cascade moves on to Gemini.
"""

import base64
import time
from collections.abc import Callable, Mapping
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from receipt_flow.domain.models import ExtractedField, ExtractionSource, ReceiptData, VatLine
from receipt_flow.domain.money import quantize
from receipt_flow.domain.names import clean_supplier_name
from receipt_flow.domain.nif import NIF_LENGTH, normalize_nif
from receipt_flow.domain.vat_id import canonical_vat
from receipt_flow.errors import ExtractionError, QuotaExceededError, TransientError

API_VERSION = "2024-11-30"
F0_PAGES = "1-2"
POLL_INTERVAL_SECONDS = 1.0
MAX_POLLS = 60

type JsonObject = Mapping[str, Any]

# Our field -> candidate Document Intelligence field names (invoice and receipt models).
_FIELD_NAMES: dict[str, tuple[str, ...]] = {
    "supplier_name": ("VendorName", "MerchantName"),
    "supplier_nif": ("VendorTaxId", "MerchantTaxId"),
    "buyer_nif": ("CustomerTaxId",),
    "document_number": ("InvoiceId",),
    "issue_date": ("InvoiceDate", "TransactionDate"),
    "total": ("InvoiceTotal", "Total"),
    "total_vat": ("TotalTax",),
}


class DocumentIntelligenceAnalyzer:
    """Implements :class:`receipt_flow.ports.DocumentAnalyzer`.

    Args:
        endpoint: Resource endpoint.
        key: Resource key.
        client: Shared ``httpx.Client``.
        sleep: Poll/backoff sleep, injected for tests.
    """

    def __init__(
        self,
        *,
        endpoint: str,
        key: str,
        client: httpx.Client,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._endpoint = endpoint.rstrip("/")
        self._headers = {"Ocp-Apim-Subscription-Key": key}
        self._client = client
        self._sleep = sleep

    def analyze(self, content: bytes, mime_type: str) -> ReceiptData:
        """Analyze a document and map its fields."""
        model = "prebuilt-invoice" if mime_type == "application/pdf" else "prebuilt-receipt"
        url = f"{self._endpoint}/documentintelligence/documentModels/{model}:analyze"
        params = {"api-version": API_VERSION, "pages": F0_PAGES}
        body = {"base64Source": base64.b64encode(content).decode()}
        response = self._send(
            lambda: self._client.post(url, params=params, json=body, headers=self._headers)
        )
        location = response.headers.get("Operation-Location")
        if response.status_code != httpx.codes.ACCEPTED or not location:
            msg = f"document intelligence rejected the document: HTTP {response.status_code}"
            raise ExtractionError(msg)
        return map_result(self._poll(location))

    def _poll(self, location: str) -> JsonObject:
        for _ in range(MAX_POLLS):
            response = self._send(lambda: self._client.get(location, headers=self._headers))
            body = response.json()
            match body.get("status"):
                case "succeeded":
                    return body.get("analyzeResult", {})
                case "failed":
                    msg = "document intelligence analysis failed"
                    raise ExtractionError(msg)
                case _:
                    self._sleep(POLL_INTERVAL_SECONDS)
        msg = "document intelligence analysis timed out"
        raise TransientError(msg)

    def _send(self, send: Callable[[], httpx.Response]) -> httpx.Response:
        # No automatic retry: on F0 a 429 means "use the next layer", not "wait".
        try:
            response = send()
        except httpx.TransportError as err:
            msg = f"document intelligence unavailable: {type(err).__name__}"
            raise TransientError(msg) from err
        if response.status_code == httpx.codes.TOO_MANY_REQUESTS or (
            response.status_code == httpx.codes.FORBIDDEN and "quota" in response.text.lower()
        ):
            msg = "document intelligence quota exhausted"
            raise QuotaExceededError(msg)
        if response.status_code >= httpx.codes.INTERNAL_SERVER_ERROR:
            msg = f"document intelligence unavailable: HTTP {response.status_code}"
            raise TransientError(msg)
        return response


def map_result(result: JsonObject) -> ReceiptData:
    """Map an ``analyzeResult`` to receipt data with per-field confidence.

    Args:
        result: The ``analyzeResult`` object.

    Returns:
        Receipt data with ``source=docintel``; unknown or malformed fields are skipped.
    """
    documents = result.get("documents") or []
    if not documents:
        return ReceiptData()
    fields: JsonObject = documents[0].get("fields", {})
    values: dict[str, ExtractedField[Any]] = {}
    for name, candidates in _FIELD_NAMES.items():
        raw = next((fields[c] for c in candidates if c in fields), None)
        if raw is None:
            continue
        value = _convert(name, raw)
        if value is not None:
            values[name] = ExtractedField(value, ExtractionSource.DOCINTEL, _confidence(raw))
    total_field = next((fields[c] for c in _FIELD_NAMES["total"] if c in fields), None)
    code = ((total_field or {}).get("valueCurrency") or {}).get("currencyCode")
    if code:
        values["currency"] = ExtractedField(
            str(code).upper(), ExtractionSource.DOCINTEL, _confidence(total_field or {})
        )
    lines = _vat_lines(fields)
    if lines:
        confidence = min(_confidence(item) for item in fields["TaxDetails"]["valueArray"])
        values["vat_lines"] = ExtractedField(lines, ExtractionSource.DOCINTEL, confidence)
    return ReceiptData(**values)


def _convert(name: str, raw: JsonObject) -> object | None:
    match name:
        case "issue_date":
            text = raw.get("valueDate")
            return date.fromisoformat(text) if text else None
        case "total" | "total_vat":
            return _amount(raw)
        case "supplier_nif":
            return canonical_vat(_text(raw))  # Portuguese NIF or a foreign VAT id
        case "supplier_name":
            return clean_supplier_name(_text(raw))
        case "buyer_nif":
            nif = normalize_nif(_text(raw))
            return nif if len(nif) == NIF_LENGTH and nif.isdigit() else None
        case _:
            return _text(raw) or None


def _text(raw: JsonObject) -> str:
    return str(raw.get("valueString") or raw.get("content") or "").strip()


def _amount(raw: JsonObject | None) -> Decimal | None:
    if raw is None:
        return None
    currency = raw.get("valueCurrency")
    value = currency.get("amount") if currency else raw.get("valueNumber")
    if value is None:
        return None
    try:
        return quantize(Decimal(str(value)))
    except InvalidOperation:
        return None


def _rate(raw: JsonObject | None) -> Decimal | None:
    if raw is None:
        return None
    if "valueNumber" in raw:
        number = Decimal(str(raw["valueNumber"]))
        return number * 100 if number < 1 else number
    text = _text(raw).replace("%", "").replace(",", ".").strip()
    try:
        return Decimal(text) if text else None
    except InvalidOperation:
        return None


def _vat_lines(fields: JsonObject) -> tuple[VatLine, ...]:
    details = fields.get("TaxDetails", {}).get("valueArray") or []
    lines = []
    for item in details:
        detail = item.get("valueObject", {})
        base = _amount(detail.get("NetAmount"))
        vat = _amount(detail.get("Amount"))
        if base is None or vat is None:
            return ()
        lines.append(VatLine(base=base, vat=vat, rate=_rate(detail.get("Rate"))))
    return tuple(lines)


def _confidence(raw: JsonObject) -> float:
    return float(raw.get("confidence", 0.0))
