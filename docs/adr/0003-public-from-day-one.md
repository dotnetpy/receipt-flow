# ADR-0003: Public repository from day one

- Status: accepted
- Date: 2026-12-18
- Supersedes: brief §13 "starts private, made public in phase 6"

## Context
The brief planned a private repository until a phase 6 history audit. The owner chose to publish immediately, after the bootstrap commit, which contained only generated scaffolding.

## Decision
The repository is public from phase 0. Before publishing: gitleaks over full history (clean) and a manual scan for emails, URLs, 9-digit numbers, phone numbers, Telegram chat IDs and Odoo hosts (clean).

Safeguards active from now on:
- Local pre-commit: gitleaks, ruff, forbidden-terms check (`.private-terms`, gitignored).
- CI: gitleaks over full history on every push and PR.
- GitHub: secret scanning + push protection, Dependabot alerts and security updates.

## Consequences
- Every commit is published immediately; there is no private window to fix mistakes. Anything leaked requires history rewriting **and** rotating the secret.
- `.private-terms` must be populated before any client-related work (phase 1 onward).
- Phase 6 becomes a confirmation audit rather than the publication gate.
