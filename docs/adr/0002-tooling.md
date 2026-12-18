# ADR-0002: Tooling — uv, ruff, ty, pytest, pre-commit, gitleaks

- Status: accepted
- Date: 2026-12-18

## Context
The project is a public portfolio piece with strict code-quality and privacy requirements.

## Decision
- **uv** for environments and locking; `requirements.txt` for Functions generated with `uv export --no-dev --no-hashes` (not committed).
- **ruff** for lint + format with rule set `E F W I N UP B SIM RUF PTH DTZ ANN D PL S T20` (Google docstrings). Each ignored rule is justified inline in `pyproject.toml`.
- **ty** (stable since 1.0, December 2026) for type checking.
- **pytest** + pytest-cov + hypothesis + respx; integration tests excluded by default via marker.
- **pre-commit** running ruff, gitleaks and a local forbidden-terms check against a gitignored `.private-terms` list. The checker never prints the matched term, so CI logs stay clean.
- **hatchling** build backend for the `src/` layout and the `receipt-flow` console script.

## Consequences
- One config file (`pyproject.toml`) for all Python tooling.
- The 90% core-coverage gate is wired in Phase 1 once `domain/`, `extraction/` and `pipeline/` have code.
