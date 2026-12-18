# functions

Azure Functions app (Python v2 programming model, Flex Consumption). It is a thin host
layer: all logic lives in the `receipt_flow` package.

| Function | Trigger | What it does |
|---|---|---|
| `telegram_webhook` | HTTP `POST /api/telegram/webhook` | Checks `X-Telegram-Bot-Api-Secret-Token`, stores the update as `PENDING`, answers fast |
| `daily_run` | Timer `%DAILY_RUN_SCHEDULE%` (NCRONTAB, UTC) | Processes everything pending and sends the daily report |

## Packaging

The deploy workflow (`.github/workflows/deploy.yml`) installs `receipt_flow` and its
dependencies for Linux / Python 3.13 into `.python_packages/` (gitignored) and publishes
this folder. Application settings come from the `APP_SETTINGS` GitHub Environment secret
([docs/deploy.md](../docs/deploy.md)).

## Run locally

Copy `local.settings.example.json` to `local.settings.json` (gitignored), add the
variables from `.env.example`, then `func start` from this folder.
