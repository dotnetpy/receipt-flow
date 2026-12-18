# ADR-0005: Adapter choices in phase 2

- Status: proposed
- Date: 2026-12-18

## Context
Phase 2 adds the adapters behind the `Protocol` ports. Several choices are not dictated by
the brief.

## Decision
- **Document Intelligence via REST (`httpx`)**, API `2024-11-30` (GA), not the SDK: one less
  dependency, and the same `respx` testing style as Telegram and Odoo. PDFs use
  `prebuilt-invoice`, images `prebuilt-receipt`; `pages=1-2` matches the F0 limit. HTTP 429 and
  quota 403 responses mean "go to the next layer", so this adapter does not retry them.
- **Gemini via `google-genai`** with `response_json_schema` and amounts as strings, so no value
  passes through `float`. Gemini's self-reported confidence is not calibrated: filled fields get
  a fixed 0.85, and deterministic validation remains the safety net. The model name has no
  default (`GEMINI_MODEL`), because current docs disagree on the latest Flash model.
- **Odoo**: JSON-2 for version 19 or later, XML-RPC before that, behind one `OdooAccounting` base
  class. The version comes from `/web/webclient/version_info`. Writes to an Odoo configured as
  `ODOO_ENV=prod` are refused unless `APP_ENV=prod`. Until phase 3 maps them to a real field,
  bill tags ("Sem documento"…) are written into the narration.
- **QR decoding**: zxing-cpp (Apache-2.0) and pypdfium2 render the first 3 PDF pages at about
  216 dpi. There are no AGPL dependencies.
- **Validation lives in `domain/`**, not `pipeline/` (brief §15 suggestion): it is pure and has
  no I/O. `pipeline/` keeps the I/O-orchestrating services.
- **Unknown supplier without a name** counts as a validation failure, so the cascade escalates
  to get the name before posting.
- **Corrections**: values typed in a reply to an error override the document's values,
  including conflicting ones, when the text rules find them explicitly (confidence ≥ 0.9).

## Consequences
- Phase 3 (Odoo discovery) must confirm: the version route, `vat` format, tag field on moves,
  and the purchase tax domain.
- `CosmosClient` contacts the account on construction, so `build_processor` is exercised only
  in phase 4 E2E tests; every adapter is unit-tested with `respx` or SDK-shaped fakes.
