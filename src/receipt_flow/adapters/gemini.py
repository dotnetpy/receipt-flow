"""Gemini layer (``google-genai`` SDK) with structured JSON output.

Gemini receives the document (or message) and the partial result, and is asked to fill
only the missing or doubtful fields. Amounts travel as strings so they never pass
through ``float``. A 429 (free-tier daily or per-minute limit) raises
:class:`QuotaExceededError`: the record waits for the next run.
"""

import json
import logging
from collections.abc import Callable, Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, ConfigDict
from pydantic import ValidationError as PydanticValidationError

from receipt_flow.domain.models import ExtractedField, ExtractionSource, ReceiptData, VatLine
from receipt_flow.domain.money import parse_amount
from receipt_flow.domain.nif import normalize_nif
from receipt_flow.errors import ExtractionError, QuotaExceededError, TransientError

logger = logging.getLogger(__name__)

# The model's own confidence is not calibrated; filled fields get a fixed value just
# above the default threshold, and deterministic validation remains the safety net.
GEMINI_CONFIDENCE = 0.85
HTTP_TOO_MANY_REQUESTS = 429
HTTP_SERVER_ERROR = 500

type Generate = Callable[[list[Any], types.GenerateContentConfig], str]

INSTRUCTIONS = """You extract data from Portuguese purchase documents (faturas, recibos,
faturas-recibo, talões) or short purchase messages for bookkeeping.
Fill ONLY these fields: {fields}. Leave any field you cannot read with certainty as null;
never guess. Already known (do not change): {known}.
Formats: NIFs are 9 digits without country prefix; dates are YYYY-MM-DD; amounts are
decimal strings with a dot (e.g. "1234.56"); rates are percentages (e.g. "23").
supplier = the seller/issuer; buyer = the customer."""


class GeminiVatLine(BaseModel):
    """One VAT line as returned by the model."""

    model_config = ConfigDict(extra="ignore")

    base: str
    vat: str
    rate: str | None = None


class GeminiReceipt(BaseModel):
    """Structured output schema."""

    model_config = ConfigDict(extra="ignore")

    supplier_nif: str | None = None
    supplier_name: str | None = None
    buyer_nif: str | None = None
    document_number: str | None = None
    issue_date: str | None = None
    total: str | None = None
    total_vat: str | None = None
    vat_lines: list[GeminiVatLine] | None = None
    project_site: str | None = None


class GeminiExtractor:
    """Implements :class:`receipt_flow.ports.LlmExtractor`.

    Args:
        generate: Sends ``contents`` with a config and returns the response text.
            Use :meth:`from_api_key` in production; tests pass a fake.
    """

    def __init__(self, generate: Generate) -> None:
        self._generate = generate

    @classmethod
    def from_api_key(cls, api_key: str, model: str) -> "GeminiExtractor":
        """Build an extractor backed by the Gemini API."""
        client = genai.Client(api_key=api_key)

        def generate(contents: list[Any], config: types.GenerateContentConfig) -> str:
            response = client.models.generate_content(model=model, contents=contents, config=config)
            return response.text or ""

        return cls(generate)

    def complete_document(
        self, content: bytes, mime_type: str, partial: ReceiptData, fields: Sequence[str]
    ) -> ReceiptData:
        """Ask Gemini for ``fields`` from a document."""
        part = types.Part.from_bytes(data=content, mime_type=mime_type)
        return self._ask([part, _prompt(partial, fields)], fields)

    def complete_text(self, text: str, partial: ReceiptData, fields: Sequence[str]) -> ReceiptData:
        """Ask Gemini for ``fields`` from a purchase message."""
        return self._ask([_prompt(partial, fields), f"Message:\n{text}"], fields)

    def _ask(self, contents: list[Any], fields: Sequence[str]) -> ReceiptData:
        config = types.GenerateContentConfig(
            temperature=0,
            response_mime_type="application/json",
            response_json_schema=GeminiReceipt.model_json_schema(),
        )
        try:
            text = self._generate(contents, config)
        except genai_errors.APIError as err:
            if err.code == HTTP_TOO_MANY_REQUESTS:
                msg = "gemini quota exhausted"
                raise QuotaExceededError(msg) from err
            if err.code >= HTTP_SERVER_ERROR:
                msg = f"gemini unavailable: HTTP {err.code}"
                raise TransientError(msg) from err
            msg = f"gemini rejected the request: HTTP {err.code}"
            raise ExtractionError(msg) from err
        try:
            answer = GeminiReceipt.model_validate_json(text)
        except PydanticValidationError as err:
            msg = "gemini returned an invalid structure"
            raise ExtractionError(msg) from err
        return to_receipt(answer, fields)


def to_receipt(answer: GeminiReceipt, fields: Sequence[str]) -> ReceiptData:
    """Keep only requested, well-formed fields.

    Args:
        answer: Parsed model output.
        fields: Fields that were requested; anything else is dropped.

    Returns:
        Receipt data with ``source=gemini``.
    """
    wanted = set(fields)
    values: dict[str, ExtractedField[Any]] = {}

    def put(name: str, value: object | None) -> None:
        if name in wanted and value not in (None, "", ()):
            values[name] = ExtractedField(value, ExtractionSource.GEMINI, GEMINI_CONFIDENCE)

    for name in ("supplier_name", "document_number", "project_site"):
        put(name, (getattr(answer, name) or "").strip())
    for name in ("supplier_nif", "buyer_nif"):
        raw = getattr(answer, name)
        put(name, normalize_nif(raw) if raw else None)
    put("issue_date", _date(answer.issue_date))
    put("total", _amount(answer.total))
    put("total_vat", _amount(answer.total_vat))
    put("vat_lines", _lines(answer.vat_lines))
    return ReceiptData(**values)


def _prompt(partial: ReceiptData, fields: Sequence[str]) -> str:
    known = {
        name: str(value.value)
        for name in ReceiptData.field_names()
        if (value := getattr(partial, name)) is not None and name not in fields
    }
    return INSTRUCTIONS.format(
        fields=", ".join(fields), known=json.dumps(known, ensure_ascii=False)
    )


def _date(text: str | None) -> date | None:
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        logger.info("gemini returned a malformed date")
        return None


def _amount(text: str | None) -> Decimal | None:
    if not text:
        return None
    try:
        return parse_amount(text)
    except ValueError:
        logger.info("gemini returned a malformed amount")
        return None


def _lines(lines: list[GeminiVatLine] | None) -> tuple[VatLine, ...] | None:
    if not lines:
        return None
    parsed = []
    for line in lines:
        base, vat = _amount(line.base), _amount(line.vat)
        if base is None or vat is None:
            return None
        rate = _amount(line.rate) if line.rate else None
        parsed.append(VatLine(base=base, vat=vat, rate=None if rate is None else rate.normalize()))
    return tuple(parsed)
