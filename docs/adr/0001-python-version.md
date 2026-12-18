# ADR-0001: Target Python 3.13

- Status: accepted
- Date: 2026-12-18

## Context
The Function App runs on Azure Functions Flex Consumption. As of December 2026, Microsoft lists Python 3.10–3.14 as GA in the runtime table, but remote build for 3.14 is not yet available on Flex, some sources still describe 3.14 on Flex as preview, and 3.15 is in public preview only.

## Decision
Target **Python 3.13** (`.python-version`, `requires-python = ">=3.13,<3.14"`, ruff `py313`, ty `3.13`).

## Consequences
- Fully supported on Flex, including remote build.
- Python 3.14-only syntax is unavailable (e.g. PEP 750 template strings); revisit once 3.14 remote build is available on Flex.
