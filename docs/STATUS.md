# Project status

Last updated: 2026-12-18. This is the hand-off between working sessions. It holds no
private data. Private values (hosts, chat ids, names) live in the gitignored
`docs/HANDOFF.local.md` and in `.env`.

Requirements: [PROJECT_BRIEF.md](PROJECT_BRIEF.md). Decisions: [adr/](adr/). Deploy guide:
[deploy.md](deploy.md).

## Phases (brief §16)

| Phase | State | Notes |
|---|---|---|
| 0. Bootstrap | ✅ done | uv, ruff, ty, pytest, pre-commit (gitleaks + private terms), CI. The repo has been public since phase 0 (ADR-0003) |
| 1. Offline core | ✅ done | NIF, money, AT QR, validation, text rules, merge; hypothesis tests |
| 2. Adapters + fakes | ✅ done | Telegram, Odoo (JSON-2 / XML-RPC), Cosmos, Blob, Document Intelligence, Gemini, QR; `receipt-flow run --dry-run` |
| 3. Odoo discovery (TEST) | ⏳ blocked | `scripts/odoo_discovery.py` is ready. There is **no test Odoo yet** (see "Next steps") |
| 4. Infra + TEST deploy | 🟡 partial | Shared resources, budget and OIDC are deployed. The deploy workflow is ready. Missing: a test Odoo and the `APP_SETTINGS` secret, then the first test deploy and an E2E run |
| 5. Dashboard | ⬜ | |
| 6. Hardening + public audit | ⬜ | |
| 7. Production | ⬜ | New Telegram groups and a new bot for production |

Quality: 409 tests, 99% coverage of domain/extraction/pipeline, ruff + ty clean. CI is green
on `main`.

## Decisions taken with the owner (beyond the brief)

| Topic | Decision | Where |
|---|---|---|
| Foreign suppliers | EU and non-EU VAT ids accepted; regime from the supplier's country (domestic / intra-EU reverse charge / non-EU) | ADR-0007 |
| Currency | Bills in EUR only. A foreign-currency invoice must be resent with the amount **paid in EUR** in the caption («pago 45,90€»); no exchange rates | ADR-0007 |
| Purchase taxes | Explicit per-environment map `PURCHASE_TAX_MAP` + `INTRA_EU_*_TAX_ID` + `NON_EU_TAX_ID`; ambiguous rates never guessed | ADR-0007 |
| Defaults confirmed | Intra-EU without goods/services → goods + review tag; intra-EU taxes = mainland; foreign VAT charged → manual booking | ADR-0007 |
| Duplicates | Not an error: recorded as ignored, with an info notice | `pipeline/processor.py` |
| Text-only messages | Still `TEXT_ONLY_POLICY=report`: a document is required. Text next to a document (within 5 min, same sender) is its caption | brief §8.7 |
| Notifications | The bot is **silent in the invoices group**. Errors, duplicates and resolutions go to the errors group, with sender, time, masked NIF, link and next step. Corrections are **new submissions**, matched by supplier + document number or total | ADR-0008 |
| Azure region | `italynorth` (westeurope refuses new customers). Automation account in `northeurope` (Free Trial limits) | `docs/deploy.md` |
| Unreadable photo | An error; the resend is booked normally, but the old error cannot be matched automatically and is closed in the dashboard | ADR-0008 |

## Azure (deployed 2026-12-18; everything free tier)
- Resource groups: `rg-receiptflow-shared`, `rg-receiptflow-test`, `rg-receiptflow-prod`.
- Shared:
  - Cosmos DB with the free tier and `totalThroughputLimit` 1000;
  - Document Intelligence F0.
- Budget: €1/month with e-mail alerts, an anomaly alert, and an Automation runbook that
  stops Function Apps tagged `budget-guard=true` every 6h.
- Entra app `receipt-flow-deploy`: OIDC for GitHub environments `test`/`prod`, with
  Contributor on the 3 RGs and RBAC Administrator on test/prod.
- GitHub environments `test` and `prod` hold the 7 Azure variables. `prod` needs
  approval and accepts `main` only. **The `APP_SETTINGS` secret is not set yet.**
- No Function App yet: it is created by the first run of the *Deploy* workflow.

## Telegram (test)
- A test bot with Group Privacy off.
- Two **supergroups**, invoices and errors, with the bot as a member. Ids are in `.env`.
- `.env` already holds the bot token, the webhook secret, both chat ids, the Document
  Intelligence endpoint and key, the Gemini key and `GEMINI_MODEL`.

## Validation done
- Read-only checks of production Odoo:
  - Odoo 19.0+e; every field we send exists;
  - the required fields have defaults;
  - 30 purchase taxes (mainland / Madeira / Azores × domestic / EU goods / EU services,
    plus 0%, 0% EU, 0% EX);
  - 1 purchase journal; 4 fiscal positions.
- Use-case rehearsal over fakes: 15 scenarios, all as expected (PT/regions/stamp duty,
  GBP→EUR, IE/US/DE, invalid VAT, duplicate, missing company NIF, text only).
- Real rehearsal (`receipt-flow rehearse`, read-only): 3 real invoices read by QR, all
  bookable (VAT exempt → 0%); text-only correctly refused.

## Useful commands
```bash
uv run ruff check && uv run ruff format --check && uv run ty check && uv run pytest
uv run receipt-flow run --dry-run                       # fakes + synthetic data
uv run receipt-flow rehearse                            # real group + real extraction; no Odoo, no replies
uv run python scripts/check_odoo_prod.py [--schema]     # production Odoo, read-only
uv run python -m scripts.odoo_discovery                 # TEST Odoo discovery (needs ODOO_ENV=test)
uv run python -m scripts.telegram_chats                 # groups the bot has seen (read-only)
uv run python -m scripts.telegram_webhook --url … [--apply]
uv run python -m scripts.app_settings --env test < .env > /dev/null   # validate APP_SETTINGS
```

## Next steps
1. **Test Odoo.** Either a free Odoo 19 trial (odoo.com, country Portugal; "One App Free"
   if offered), or the specialist's copy of production. Then fill `ODOO_*` in `.env`
   (`ODOO_ENV=test`) and run the discovery.
2. **Production-structure check before go-live.** Some production rules only show on a real
   write: automated actions, Studio constraints, lock dates, API user rights. The plan is
   the specialist's copy, or **one controlled €1.00 draft in production** with an existing
   supplier and reference `TESTE RECEIPT-FLOW — APAGAR`, deleted right away. This is a
   production write, so it needs the owner's explicit approval first.
3. Set the purchase tax map for test (from discovery) and for prod. Observed prod map:
   `23:5,13:6,6:7,22:22,12:23,5:24,16:34,9:35,4:36,0:8`, EU G 13, EU S 14, EX 12. The
   accountant must confirm it.
4. Fill the `APP_SETTINGS` secret (`test`), then run *Deploy* (`what-if` → `deploy` with
   `set_webhook`) and an E2E test with the test groups.
5. Open questions for the accountant:
   - exempt invoices: is a generic 0% tax enough, or are there exemption-reason taxes?
   - expense account and journal, set explicitly.
6. Security: **rotate** the test bot token, the Gemini key and the production Odoo API
   keys, because they were pasted in chat. Put the new values straight into `.env`.
7. Phase 5 (dashboard), then hardening and production (new groups and a new bot).

## Suggested improvements (not done)
- Text rules: accept `.` and `;` as separators («3 sacos. Loja X. 40 euros»).
- Look up the supplier name (VIES / Gemini) when a QR invoice comes from an unknown
  supplier.
