# CLAUDE.md — ReceiptFlow

Full requirements: `docs/PROJECT_BRIEF.md`. Decisions: `docs/adr/`.
Current state and next steps: `docs/STATUS.md` (read first). Private context: `docs/HANDOFF.local.md` (gitignored).

## Working rules
- Work in phases (brief §16); stop at each checkpoint for approval.
- Repo is PUBLIC since phase 0 (ADR-0003): every commit is published; run checks before committing.
- Ask before: Azure create/change/delete, any Odoo write (test included), anything prod, `git push`, making the repo public.
- Never request secrets in chat; name the env var and where it lives (`.env`, GitHub Environment secret, Azure app setting).
- Verify versions/limits against current docs; flag contradictions with the brief.

## Conventions
- Python 3.13 (ADR-0001), uv, `src/` layout, `pyproject.toml` is the single config source.
- Checks: `uv run ruff check && uv run ruff format --check && uv run ty check && uv run pytest`.
- Domain: frozen slotted dataclasses + enums; boundaries: pydantic; adapters: `Protocol` + constructor DI; no globals.
- Money = `Decimal` (ROUND_HALF_UP, 2dp). Datetimes tz-aware (UTC storage, Europe/Lisbon business dates).
- Exceptions derive from `ReceiptFlowError`; never silent `except`.
- Logs: no message content, NIFs masked.
- User-facing text in pt-PT; everything else in English.
- Tests: pytest functions, fakes over mocks, `respx` for HTTP, `@pytest.mark.integration` excluded by default; hypothesis for NIF/QR/totals.

## Privacy
- No company name, Odoo hosts, chat IDs, bot usernames, real NIFs, emails, phones in tracked files.
- `.private-terms` (gitignored) + `scripts/check_private_terms.py` pre-commit hook enforce it; gitleaks for secrets.
- Real samples live only in `samples/` (gitignored).

## Local setup
- `uv sync && ~/.local/bin/pre-commit install` (pre-commit installed via `uv tool`).
