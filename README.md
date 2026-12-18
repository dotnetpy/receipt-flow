# ReceiptFlow

> Event-driven ETL that turns invoices and receipts shared in Telegram into draft vendor bills in Odoo — QR/OCR/LLM extraction cascade on Azure's free tier.

[![CI](https://github.com/dotnetpy/receipt-flow/actions/workflows/ci.yml/badge.svg)](https://github.com/dotnetpy/receipt-flow/actions/workflows/ci.yml)
![Python 3.13](https://img.shields.io/badge/python-3.13-blue)
![core coverage ≥ 90%](https://img.shields.io/badge/core%20coverage-%E2%89%A590%25-brightgreen)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

## Problem and context
An international home builder operating in Portugal, Brazil and across Europe collects proof
of purchase from its Portuguese operation in a Telegram group. These arrive as invoice PDFs,
receipt photos, and free-text messages such as *"10 sacos cimento, Loja X, 45,90€, NIF 5…"*.
("Fatura" is Portuguese for invoice.) Someone then has to type all of it into Odoo.

ReceiptFlow reads the group and posts validated **draft** vendor bills to Odoo, with the
original document attached. When it cannot read something it replies in the group (in
European Portuguese) asking for a correction, and every day it sends a report of the errors
still open. It runs on its own in the cloud at zero cost.

## Architecture
```mermaid
flowchart LR
    TG[Telegram group] -->|webhook + secret token| WH[Function: HTTP trigger]
    WH --> BR[(Bronze<br/>Cosmos messages + Blob raw/)]
    TM[Function: daily timer] --> BR
    TM --> EX[Extract<br/>QR → DocIntel → Gemini]
    EX --> VA[Normalize + validate<br/>deterministic rules]
    VA -->|ok| OD[Odoo: draft bill + attachment]
    VA -->|data error| ER[Bot reply in the group<br/>+ alert in the errors group]
    OD --> GO[(Gold<br/>posted bills, runs)]
    ER --> EE[(Errors + lifecycle)]
    TM --> RP[Daily report<br/>summary + XLSX]
    GO --> SWA[Static Web App dashboard]
    EE --> SWA
```

The core (`src/receipt_flow/`) follows a simple hexagonal layout. `domain/` and
`extraction/` are pure code with no I/O. `pipeline/` orchestrates the steps through
`Protocol` ports (`ports.py`). `adapters/` holds the Telegram, Odoo, Cosmos, Blob, Document
Intelligence, Gemini and QR implementations, plus in-memory fakes. `functions/` is a thin
Azure Functions host on top.

## Data flow (bronze / silver / gold)
| Layer | What | Where |
|---|---|---|
| **Bronze** | Raw Telegram updates (verbatim JSON) and downloaded files | `{env}-messages`, Blob `raw/` |
| **Silver** | Extracted and normalized records with field-level lineage (`value`, `source`, `confidence`) | in-run `ReceiptData` → error/bill records |
| **Gold** | Bills posted to Odoo (with duplicate keys), run metrics, errors and their lifecycle | `{env}-posted`, `{env}-runs`, `{env}-errors`, Blob `reports/` |

Processing is **idempotent**. A webhook retry is ignored, because messages use
`chat:message` ids. A message leaves `PENDING` only after its outcome is stored. Before a bill
is created, the duplicate keys and Odoo itself are both checked.

## Extraction cascade
```
Image/PDF:  AT QR code  ──►  Document Intelligence (F0)  ──►  Gemini (structured output)
Text:       rules (regex + NIF check digit)  ──────────────►  Gemini
```
- **AT QR code** (Portaria 195/2020): deterministic, confidence 1.0. It gives the NIFs,
  date, document id, ATCUD, VAT lines per tax region, and totals.
- **Document Intelligence**: `prebuilt-invoice` for PDFs, `prebuilt-receipt` for photos,
  with per-field confidence.
- **Gemini** receives the document **and the partial result**, and fills only the missing or
  doubtful fields.

A field is **escalated** to the next layer when:
- it is required and missing;
- its confidence is below the threshold (0.8 by default);
- deterministic validation fails;
- the supplier is unknown to Odoo and has no name yet.

Quotas move work to another layer or another day rather than causing failures. When F0
returns 429, the record goes to Gemini. When Gemini's daily limit is reached, the record
stays `PENDING` until tomorrow; this is not an error. If two layers disagree on a trusted
critical field (NIF, date, total, VAT), the record is **reported, never posted**.

## Data quality rules
These rules are deterministic and never use AI (`domain/validation.py`).
- **NIF**: 9 digits, an officially assigned prefix, and a valid mod-11 check digit. Tested
  with hypothesis.
- **Foreign suppliers**: an EU VAT id (VIES formats) or another country's VAT id is
  accepted. The tax regime (domestic, intra-EU reverse charge, non-EU) comes from the
  supplier's country ([ADR-0007](docs/adr/0007-foreign-suppliers-and-currencies.md)).
- **Currency**: bills are booked in EUR only. A foreign-currency invoice is booked at the
  euro amount actually paid, which the sender gives in a reply or caption ("pago 45,90€"),
  so no exchange rate is ever applied.
- **Date**: not in the future and no older than 365 days (configurable).
- **Totals**: Σ(base + VAT) = total within €0.02, and Σ VAT = total VAT.
- **VAT rates** map to Odoo purchase taxes through an explicit per-environment table
  (`PURCHASE_TAX_MAP`), because Portuguese charts hold several taxes per rate. Ambiguous
  rates are never guessed. QR rate classes are matched by the implied rate.
- **Duplicates**: file SHA-256, (supplier NIF + document number), ATCUD, and the bill
  reference in Odoo.
- **Money** is always `Decimal`, rounded `ROUND_HALF_UP` to 2 places. Datetimes are
  timezone-aware: stored in UTC, with business dates in `Europe/Lisbon`.

## Data model
Cosmos DB for NoSQL, free tier, one database with 1000 RU/s shared, containers prefixed by
environment ([ADR-0004](docs/adr/0004-cosmos-partition-keys.md)):

| Container | Partition key | Document |
|---|---|---|
| `{env}-messages` | `/chat_id` | Ingested message: sender, type, `file_id`, reply link, status, attempts, raw update |
| `{env}-errors` | `/chat_id` | Reason, lifecycle state, message ids, bot notification id, best-known NIF/total |
| `{env}-posted` | `/chat_id` | Odoo bill id and duplicate keys |
| `{env}-runs` | `/month` | Run metrics: groups, posted, errors, ignored, deferred, posts by extraction layer |

Every document carries a `schema_version`.

## Error lifecycle
```mermaid
stateDiagram-v2
    [*] --> OPEN: bot replies under the message
    OPEN --> RESUBMITTED: someone replies with a correction
    RESUBMITTED --> RESOLVED: reprocessed and posted
    RESUBMITTED --> OPEN: still invalid (bot replies again)
    OPEN --> PROBABLY_RESOLVED: similar bill from the same sender posted later
    OPEN --> IGNORED: admin (dashboard)
    OPEN --> RESOLVED_MANUALLY: admin (dashboard)
```

Network failures, an unavailable Odoo or an exhausted quota count as **transient**. They are
retried on later runs, up to 3 times, and only then reported as an error. Values typed in a
reply ("total 12,30€") override what was read from the document.

## Free-tier engineering
Everything runs on permanently free tiers. The only exception is Blob storage, which is free
for the first 12 months and kept tiny by lifecycle rules. All of it is written in Bicep and
guarded ([infra/README.md](infra/README.md), [ADR-0006](docs/adr/0006-infrastructure-layout.md)):
- **Cosmos DB free tier**, with the account's total throughput hard-capped at 1000 RU/s, a
  single region, and provisioned (not serverless) capacity.
- **Functions Flex Consumption** that scales to zero: no always-ready instances, the
  smallest instances, and the lowest instance cap.
- **Document Intelligence F0**, with Gemini's free tier as overflow.
- **Log Analytics** with a daily ingestion cap and sampling, and nothing sensitive logged.
- A **€1 budget** with alerts, a runbook that **stops the Function Apps** once the budget is
  spent, and a cost-anomaly alert.

## Security and privacy
- The repository is public by design ([ADR-0003](docs/adr/0003-public-from-day-one.md)):
  - no company identifiers, hosts, chat ids, NIFs, emails or real samples;
  - a pre-commit hook checks for a private list of forbidden terms, and gitleaks runs
    locally and in CI.
- Test data is synthetic: random NIFs that pass the check digit, and generated PDFs and
  photos with real AT QR codes (`scripts/generate_fixtures.py`).
- **Webhook**: the `secret_token` header is compared in constant time, and only the
  configured group is accepted.
- **Odoo**: the code refuses to write to production unless `APP_ENV=prod`, and bills are
  always created as **drafts**.
- **Logs**: no message content, NIFs masked (`******567`), and no bot token in error
  messages.
- **Secrets**: Azure-internal keys go from Bicep straight into app settings. External
  secrets come from GitHub Environment secrets. Deployments use OIDC, with no long-lived
  credentials.

## Running locally
```bash
uv sync
uv run receipt-flow run --dry-run          # whole pipeline over fakes + synthetic data
uv run receipt-flow rehearse               # real Telegram group + real extraction; no Odoo writes, no replies
uv run python -m scripts.generate_fixtures # synthetic PDFs/photos with AT QR codes → data/fixtures
```
The dry run goes through every path: a QR invoice, an OCR receipt, a Gemini-completed
receipt, a duplicate, a text-only purchase, an unreadable photo, an irrelevant message, and
the daily report.

To run against real services, copy `.env.example` to `.env` (gitignored), fill it in, and
use `uv run receipt-flow run`. The Function App is in [`functions/`](functions/).

## Testing
```bash
uv run ruff check && uv run ruff format --check && uv run ty check && uv run pytest
```
- The tests are pytest functions using fakes rather than mocks, `respx` for HTTP, and
  hypothesis for NIFs, QR payloads and totals.
- Integration tests (`@pytest.mark.integration`) are excluded by default.
- CI enforces **≥ 90% coverage** on `domain/`, `extraction/` and `pipeline/`.

## CI/CD
- **`ci.yml`** (push/PR) runs:
  - ruff, ty, and pytest with coverage;
  - gitleaks over the whole history;
  - compilation of every Bicep template.
- **`deploy-test.yml` / `deploy-prod.yml`** (phase 4): OIDC to Azure, `what-if` first.
  Prod is manual and needs a reviewer.
- Dependabot keeps actions and dependencies current.

## Roadmap
| Phase | Status |
|---|---|
| 0. Bootstrap | ✅ |
| 1. Offline core (NIF, QR, validation, rules) | ✅ |
| 2. Adapters + fakes + dry run | ✅ |
| 3. Odoo discovery (read-only) | 🔄 |
| 4. Infra + test deploy + E2E | 🔄 templates ready |
| 5. Dashboard (Static Web Apps) | ⏳ |
| 6. Hardening + public audit | ⏳ |
| 7. Production | ⏳ |

## Decisions
See [`docs/adr/`](docs/adr/).

## License
MIT
