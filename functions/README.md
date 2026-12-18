# functions

Azure Functions app (Python v2 programming model, Flex Consumption). It is a thin host
layer: all logic lives in the `receipt_flow` package.

| Function | Trigger | What it does |
|---|---|---|
| `telegram_webhook` | HTTP `POST /api/telegram/webhook` | Checks `X-Telegram-Bot-Api-Secret-Token`, stores the update as `PENDING`, answers fast |
| `daily_run` | Timer `%DAILY_RUN_SCHEDULE%` (NCRONTAB, UTC) | Processes everything pending and sends the daily report |

## Packaging

The deploy workflow builds the package:

```bash
uv export --no-dev --no-hashes --no-emit-project --group functions > functions/requirements.txt
uv build --wheel --out-dir functions/.wheels   # receipt_flow itself
```

Both files are gitignored. Application settings (see `.env.example`) come from GitHub
Environment secrets.

## Run locally

Copy `local.settings.example.json` to `local.settings.json` (gitignored), add the
variables from `.env.example`, then `func start` from this folder.
