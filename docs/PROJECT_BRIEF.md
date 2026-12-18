# ReceiptFlow — Project Brief

## 1. Role and working rules

You will build with me, in phases, an ETL pipeline that reads messages (text, photos, PDFs) from a Telegram group, extracts invoice and receipt data, validates it, and creates draft vendor bills in Odoo, with an error report and a web dashboard.

Mandatory rules:

1. **Work in phases** (section 16). At the end of each phase, stop, summarize what was done, and wait for my approval.
2. **Ask for explicit confirmation before:** creating, changing or deleting Azure resources; any write to Odoo (including the test environment); any action in the production environment; `git push`; making the repository public.
3. **Secrets:** never ask me to paste keys, passwords or tokens in the chat. Read everything from environment variables / `.env` (gitignored). When you need a secret, tell me the variable name and where to put it (local `.env`, GitHub Environment secret, or Azure app setting) and I will handle it.
4. **Steps that require a browser or accounts** (BotFather, Google AI Studio, Azure portal, Odoo user, GitHub settings): write step-by-step instructions for me. I will carry them out, possibly with help from Claude in Chrome / computer use.
5. **Verify before assuming:** supported versions (Python on Azure Functions Flex Consumption, `ty` status, SDKs), free-plan limits and the Odoo version. If current documentation contradicts this brief, tell me before proceeding.
6. Maintain a `CLAUDE.md` at the root with conventions and decisions, and record relevant architecture decisions as ADRs in `docs/adr/`.

## 2. Project identity

| Item | Value |
|---|---|
| Name | **ReceiptFlow** |
| GitHub repository | `receipt-flow` |
| Python package | `receipt_flow` |
| CLI command | `receipt-flow` |
| Repo description | *Event-driven ETL that turns invoices and receipts shared in Telegram into draft vendor bills in Odoo — QR/OCR/LLM extraction cascade on Azure's free tier.* |
| Topics | `data-engineering`, `etl`, `azure-functions`, `cosmos-db`, `odoo`, `telegram-bot`, `ocr`, `llm`, `python` |

## 3. Context

- An international home builder (operating in Portugal, Brazil and elsewhere in Europe; a client of a freelance project of mine) receives, in its Portuguese operation, proof of purchases in a Telegram group: invoice PDFs, receipt photos and free-text messages (e.g., a mason who buys cement at a store and writes "10 sacos cimento, Leroy, 45,90€, NIF 5xxxxxxxx").
- I reconcile the company's accounts in Odoo (enterprise plan, Portuguese localization, with **test** and **production** environments and separate API keys).
- **The code and infrastructure are mine**, not the company's. The repository will be **public** as a **data engineering** portfolio project. No data from the company or from me may be exposed (section 13).

## 4. Non-negotiable requirements

1. **Zero cost.** Only permanent free plans. Accepted exception: Blob Storage (the Function App's Storage Account), free for the first 12 months of the Azure account, protected by all the guardrails in section 11.
2. **Fully autonomous:** runs in the cloud without my computer on and without manual action.
3. **Two isolated environments (test and prod)**, with separate bots, groups, keys and configuration.
4. **Safe public repository:** zero secrets, zero real data, zero company identifiers (section 13).
5. End-user messages (Telegram, reports, dashboard) in **European Portuguese (pt-PT)**. Code, identifiers, commits, README and docs in **English**.

## 5. Stack

| Area | Choice |
|---|---|
| Language | Python with **type hints** throughout |
| Project management | **uv** (for Functions, generate `requirements.txt` with `uv export --no-dev --no-hashes`) |
| Lint/format | **ruff** (`ruff check`, `ruff format`) |
| Type checking | **ty** |
| Tests | **pytest** (+ pytest-cov, hypothesis; respx or equivalent for HTTP mocks) |
| Web framework (if needed) | **FastAPI** |
| Config | pydantic-settings (per environment) |
| Compute | Azure Functions, **Flex Consumption**, Python v2 programming model |
| Database | Azure **Cosmos DB for NoSQL, free tier** |
| Files | Azure **Blob Storage** (the Function App's Storage Account) |
| OCR/extraction | **QR (Portuguese Tax Authority, AT) → Azure AI Document Intelligence F0 → Gemini API (free tier)** |
| Dashboard | Azure **Static Web Apps Free** (static frontend with no build step + API in managed functions) |
| IaC | **Bicep** |
| CI/CD | GitHub Actions + OIDC to Azure (no long-lived credentials) |
| PDF/image | pypdfium2 and pdfplumber (avoid AGPL dependencies such as PyMuPDF), zxing-cpp for QR, Pillow |
| Reports | openpyxl (XLSX) |

## 6. Python code standards (mandatory)

Idiomatic, **Pythonic**, readable and explicit code, following the Zen of Python.

**Style and tooling**
- PEP 8 enforced by `ruff format`. `ruff check` rules at minimum: `E`, `F`, `W`, `I`, `N`, `UP`, `B`, `SIM`, `RUF`, `PTH`, `DTZ`, `ANN`, `D` (Google-style docstrings), `PL` (sensible subset), `S`, `T20`. Justify each disabled rule with a comment.
- `ty` passes with no errors in CI. `src/` layout. `pyproject.toml` as the single source of configuration.

**Types and models**
- Type hints on all public functions, methods and attributes. Modern syntax: `list[str]`, `X | None`, `type` aliases, `Self`, `Literal`, `TypedDict` where appropriate. Avoid `Any`.
- **Domain:** `@dataclass(frozen=True, slots=True)` and `StrEnum`/`Enum` for closed sets of values (states, error reasons, extraction sources).
- **Boundaries** (external APIs, config, Telegram/Odoo/Gemini payloads, Cosmos documents): validated **pydantic** models.
- **Adapter interfaces** with `typing.Protocol`; constructor-based dependency injection; no global state or hidden singletons.

**Data correctness**
- **Money is always `Decimal`**, never `float`, with explicit rounding (`ROUND_HALF_UP`, 2 decimal places).
- **Timezone-aware** `datetime` (`zoneinfo`; `Europe/Lisbon` for business dates, UTC for storage).
- `pathlib.Path` instead of `os.path`; f-strings; context managers for files, HTTP clients and resources.
- Comprehensions and generators where they add clarity; small pure functions in the core; no mutable default arguments; `UPPER_SNAKE_CASE` constants; `match` where it simplifies branching.

**Errors and logging**
- Custom exception hierarchy (e.g., `ReceiptFlowError` → `ExtractionError`, `ValidationError`, `TransientError`, `OdooError`). Never a bare `except:` or a silent `except Exception:`; catch specific exceptions and preserve the cause with `raise ... from err`.
- EAFP where idiomatic, without hiding errors.
- `logging` module with structured logs and correct levels; personal data masked (partial NIF, no message content).
- HTTP with `httpx`, **explicit timeouts**, and retries with backoff only for transient errors.

**Documentation**
- Google-style docstrings on public modules, classes and functions, explaining the why rather than the obvious. Comments only where intent is not evident.
- Descriptive English names; no obscure abbreviations.

**Tests**
- Idiomatic pytest: test functions (not `unittest` classes), fixtures, `@pytest.mark.parametrize`, Arrange-Act-Assert, one behavior per test.
- Property-based tests (`hypothesis`) for NIF validation, the QR parser and total calculations.
- Adapter fakes instead of brittle mocks; `respx` for HTTP; integration tests marked (`@pytest.mark.integration`) and excluded from the default CI run.
- Minimum 90% coverage on the core (`domain/`, `extraction/`, `pipeline/`).

## 7. Architecture

```
Telegram group (invoices) ──► Bot webhook ──► Function: HTTP trigger
                                                │ validates secret_token, stores raw update (bronze)
                                                ▼
                                    Cosmos DB (metadata) + Blob (raw)
                                                ▲
                       Function: timer trigger (daily) ── processes all PENDING items
                                                │
     extract (QR → Document Intelligence → Gemini) → normalize → validate
                                                │
             Odoo (draft vendor bill + attachment)   │   errors → bot replies + XLSX report
                                                ▼
                                    Cosmos DB (silver/gold) + Blob (reports)
                                                ▲
                  Static Web App (invitation-only auth) ── dashboard + API
```

Data engineering framing (for the README): **bronze** (raw updates and files), **silver** (extracted and normalized records with field-level lineage) and **gold** (bills posted to Odoo, run metrics, errors) layers. Processing is **idempotent** and safe to re-run.

## 8. Pipeline

### 8.1 Ingestion (webhook, real time)
- Telegram Bot API with `setWebhook` and `secret_token`. Reject requests without the correct header.
- Respond fast (200). Store the raw update and metadata (chat, message_id, sender, date, type, `file_id`, `reply_to_message_id`) with status `PENDING`.
- Ignore messages from chats other than the configured group.
- The bot needs privacy mode disabled (my task).

### 8.2 Daily processing (timer)
- Process **everything `PENDING` or scheduled for retry**, not only "today".
- Download files via `getFile` (20 MB Bot API limit) to Blob `raw/`.
- **Grouping:** messages from the same sender within a configurable window (default 5 min) form one record (e.g., photo + "this was for site X").
- **Classification:** document (image/PDF), text with purchase data, or irrelevant (ignored and excluded from the error report).

### 8.3 Extraction cascade
**Image/PDF:**
1. **AT QR code** (Portaria 195/2020; official spec at `info.portaldasfinancas.gov.pt`, "Especificações Técnicas Código QR"). Payload of `KEY:value` pairs separated by `*` (A = issuer NIF, B = buyer NIF, D = document type, F = date YYYYMMDD, G = document ID, H = ATCUD, I*/J*/K* = taxable bases and VAT per tax region, N = total tax, O = total, etc.). For PDFs, render pages and search for the QR.
2. **Document Intelligence F0**: `prebuilt-receipt` for receipts and `prebuilt-invoice` for invoices (choose by heuristic, or try both with a criterion). Use per-field confidence. Mind F0 limits (500 pages/month, only the first pages of each document).
3. **Gemini** (`google-genai` SDK, current Flash model, structured output with JSON schema), given the image **and the partial result**, instructed to fill only missing or doubtful fields.

**Text:**
1. **Rules** (regex + validation): NIF, euro amounts, dates, store name.
2. **Gemini** for whatever the rules cannot resolve.

**Escalate to the next layer** when: a required field is missing; confidence < threshold (default 0.8, configurable); validation fails; or the service quota is exhausted (F0 429 → Gemini; Gemini daily limit → item stays `PENDING` for the next day, not an error).

**Lineage:** each field stores `value`, `source` (qr | docintel | gemini | rules) and `confidence`. If layers disagree on a high-confidence field (e.g., total), raise a "conflicting values" error instead of posting.

### 8.4 Normalization and validation (deterministic rules, never AI)
- Portuguese NIF: 9 digits + check digit (mod 11). Exhaustive tests.
- Plausible date (not in the future, not older than a configurable limit).
- Bases + VAT = total (configurable rounding tolerance).
- VAT rates **read from the purchase taxes configured in Odoo**, never hardcoded.
- Duplicates: file hash, (supplier NIF + document number) and ATCUD; also check in Odoo.
- Minimum to post: supplier (valid NIF, or a name existing in Odoo), date, total, VAT (rate or amount).

### 8.5 Loading into Odoo
- Detect the version. **Odoo ≥ 19: JSON-2 API** (`/json/2/<model>/<method>`, bearer API key). Earlier versions: XML-RPC. Wrap both behind a single client interface.
- Dedicated integration user (created by the company).
- Unknown supplier: **create automatically** (`res.partner`, company, `vat` = "PT"+NIF, name from a reliable source: Document Intelligence/Gemini/VIES lookup when possible), tagged "Criado via Telegram". Without a valid NIF or reliable name: error, do not create.
- Create `account.move` `in_invoice` **always as draft**, with `ref`, date, lines per VAT rate (a single line per rate when there is no detail), the original attachment (`ir.attachment`) and a note with the source (Telegram message link, extraction layer).
- **Safeguard:** code refuses to write to production unless `APP_ENV=prod`. Tests never use production Odoo.

### 8.6 Errors, reprocessing and notifications
- **Transient** (Odoo unavailable, quota exhausted, network): automatic retry on subsequent runs, up to 3 times (configurable), then treated as a data error.
- **Data errors** (unreadable, missing/invalid NIF, mismatched totals, unidentified supplier, not an invoice): the bot **replies to the original message** in the invoices group (pt-PT), asking for the correction as a reply to that message.
- A reply (`reply_to_message_id`) to a message with an error → link it to the original error and reprocess.
- Safety net: if a new bill from the same sender is posted with a supplier/amount similar to an open error, mark that error "probably resolved" (confirmed in the dashboard).
- Lifecycle: `OPEN → RESUBMITTED → RESOLVED`, or `IGNORED`, or `RESOLVED_MANUALLY`.
- **Daily report** in the errors group (summary message + XLSX stored in Blob `reports/`): new errors, still-open errors with age in days, summary of resolved ones. Send the summary even with zero errors (acts as a heartbeat).

### 8.7 Configurable policies (pending client decisions)
- `TEXT_ONLY_POLICY`: `report` (default, ask for the document) | `draft_tagged` (post as draft tagged "Sem documento").
- `MISSING_BUYER_NIF_POLICY`: `report` (default) | `draft_tagged`.
- `EXTRACT_PROJECT_SITE`: `false` (default). When `true`, extract the construction site and map it to an analytic account.

## 9. Data model (Cosmos DB)

One **free tier** account, one database with **1000 RU/s shared throughput**, containers prefixed by environment (free tier allows one account per subscription and one free shared database). For example: `{env}-messages`, `{env}-records`, `{env}-runs`, `{env}-errors`. Choose suitable partition keys and justify them in an ADR. Documents carry a `schema_version`.

## 10. Dashboard

- Static Web Apps **Free**: simple static frontend (HTML + JS, no build step) and an API in **Python managed functions**. If FastAPI runs on managed functions (via `AsgiFunctionApp`), use it; otherwise, plain HTTP triggers. **Verify first** and record it in an ADR (linked backends require the Standard plan, which is out of scope).
- Managed authentication (Microsoft / GitHub account), **invitation-only access**: `reader` and `admin` roles in `staticwebapp.config.json`. Users without a role see nothing.
- Pages: daily runs (counts, duration, % resolved per layer QR/DocIntel/Gemini); errors with filters (state, reason, sender, date) and a link to the message; report downloads.
- `admin` actions: reprocess, ignore, confirm "probably resolved".
- Future phase: fix missing fields directly in the dashboard.

## 11. Infrastructure (Bicep) and cost guardrails

All resources in Bicep, parameterized per environment, in an EU region. Generic names, without the company name. Before any deployment: run `what-if`, show me the result and wait for approval.

Mandatory guardrails:
- **Cosmos DB:** `enableFreeTier: true` (creation only), single region, shared throughput ≤ 1000 RU/s, **account total throughput limit = 1000 RU/s**, provisioned mode (not serverless), default periodic backup.
- **Functions Flex:** no always-ready instances, smallest instance memory, lowest allowed `maximumInstanceCount`.
- **Application Insights / Log Analytics:** low daily ingestion cap, sampling, never log message content or full NIFs.
- **Storage:** LRS, lifecycle rules (delete `raw/` X days after posting to Odoo; `reports/` after Y days).
- **Document Intelligence:** **F0** SKU only (one F0 per subscription, shared by test and prod; CI tests use mocks).
- **Static Web Apps:** Free SKU.
- Subscription **budget** (e.g., €1) with alerts at 50/80/100% actual and 100% forecasted, plus an action group that **stops the Function Apps** when the limit is reached (Automation runbook or alternative; confirm the guardrail itself incurs no cost, otherwise keep email-only and document it).
- **Cost anomaly alert** (if not possible in Bicep, instructions for me to create it in the portal).
- Document every guardrail in a README "Free-tier engineering" section.

Runtime secrets: Function App / SWA app settings populated by the pipeline from GitHub Environment secrets (avoid Key Vault due to per-operation cost, or justify it in an ADR if it is free).

## 12. CI/CD

- `ci.yml` (push/PR): `uv sync`, `ruff check`, `ruff format --check`, `ty check`, `pytest` with coverage (integration tests marked and disabled by default), **gitleaks**.
- `deploy-test.yml`: automatic on push to `main`, `test` environment.
- `deploy-prod.yml`: manual (`workflow_dispatch`), `production` environment with **required reviewer** (me).
- Azure login via **OIDC** (federated credentials per environment).
- Dependabot enabled. GitHub secret scanning and push protection enabled.

## 13. Public repository without exposing data

- `.gitignore`: `.env*` (except `.env.example`), `data/`, `samples/`, `*.local.*`, real infra parameters, generated reports.
- **Never in the repo:** company name, Odoo URLs/database name, chat IDs, bot usernames, emails, phone numbers, real NIFs, resource names that identify the client, real data in fixtures/logs/screenshots/commits.
- **Synthetic test data:** build a generator (`scripts/generate_fixtures.py`) for fake invoices/receipts (PDF and image) with QR codes per the AT spec and random NIFs that pass the check digit. Real samples I provide stay in `samples/` (gitignored) and are used locally only.
- Local list of forbidden terms in `.private-terms` (gitignored) + a script/pre-commit hook that fails if any appears in tracked files.
- The repository starts **private**. In phase 6, run a full audit (gitleaks over the whole history + forbidden terms) and make it public only with my approval. Anything committed stays in history.
- MIT license (confirm with me).

## 14. README and documentation (portfolio standard)

README with: problem and context (anonymized: "an international home builder operating in Portugal, Brazil and across Europe"; the pipeline handles invoices from the Portuguese operation; "fatura" is Portuguese for invoice), a Mermaid architecture diagram, bronze/silver/gold data flow, the extraction cascade and its escalation criteria, data quality rules, data model, error lifecycle, a "Free-tier engineering" section, security/privacy, running locally with fakes, testing, CI/CD, badges, roadmap and decisions (link to `docs/adr/`). No screenshots with real data.

## 15. Suggested structure (adjust and justify if needed)

```
.
├── src/receipt_flow/            # domain + application (no Azure dependency)
│   ├── domain/                  # models, nif, money, validation, policies
│   ├── extraction/              # qr, docintel, gemini, text_rules, cascade
│   ├── adapters/                # telegram, odoo (json2/xmlrpc), cosmos, blob
│   ├── pipeline/                # grouping, classify, process_run, errors, report
│   └── config.py
├── functions/                   # Function App (webhook + timer), thin layer
├── dashboard/                   # SWA: static frontend + api/
├── infra/                       # Bicep + generic example parameters
├── scripts/                     # generate_fixtures, audit_public, set_webhook
├── tests/                       # unit/, integration/ (marked), synthetic fixtures
├── docs/                        # adr/, odoo-discovery (anonymized), runbooks
├── .github/workflows/
├── CLAUDE.md
├── README.md
└── pyproject.toml
```

Simple hexagonal architecture: the core is testable offline, adapters sit behind `Protocol` interfaces with fakes for tests. A local command `uv run receipt-flow run --dry-run` runs the pipeline end to end with fakes.

## 16. Phases and checkpoints

| Phase | Deliverable | Checkpoint |
|---|---|---|
| 0. Bootstrap (local) | Structure, uv, ruff, ty, pytest, pre-commit (gitleaks + forbidden terms), CI, `CLAUDE.md`, README skeleton, `.env.example` | Review; then create the **private** repo with `gh` (with approval) |
| 1. Offline core | Models, NIF, QR parser, validation, text rules, policies, synthetic fixture generator; high coverage | Test review |
| 2. Adapters + fakes | Interfaces and Telegram/Odoo/Cosmos/Blob/DocIntel/Gemini clients; cascade; local end-to-end dry run | Dry-run demo |
| 3. Odoo discovery (TEST, read-only) | Version, required fields, journals, purchase taxes, accounts, tags; anonymized `docs/odoo-discovery.md` + real values in a gitignored local file | I confirm the mapping |
| 4. Infra + TEST deploy | Bicep with cost guardrails, what-if, deploy (with approval), OIDC, test bot webhook, E2E with the test group and test Odoo (drafts) | E2E validation |
| 5. Dashboard | SWA with invitations and roles, pages and actions | Access test with a guest |
| 6. Hardening + public audit | Observability, retries, report, runbooks, history audit; make the repo public (with approval) | Approval to publish |
| 7. Production | Approved manual deploy, production bot webhook, monitoring of the first runs | Go-live |

Start with **Phase 0**. Before writing code, present a short plan for the phase and any questions you have.