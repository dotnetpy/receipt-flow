#!/usr/bin/env bash
# Validate APP_SETTINGS (dotenv) into $RUNNER_TEMP/settings.json and mask identifying
# values (tokens, keys, chat ids, Odoo host/db/user), so they never show in the public logs.
# Policy values such as "test" or "goods" are left unmasked to keep the logs readable.
set -euo pipefail
umask 077
printf '%s\n' "$APP_SETTINGS" \
  | uv run python -m scripts.app_settings --env "$TARGET_ENV" > "$RUNNER_TEMP/settings.json"
jq -r 'to_entries[]
  | select(.key | test("TOKEN|SECRET|KEY|CHAT_ID|ODOO_URL|ODOO_DATABASE|ODOO_USERNAME"))
  | .value' "$RUNNER_TEMP/settings.json" | while IFS= read -r value; do
  [ -n "$value" ] && echo "::add-mask::$value"
done
echo "app settings: $(jq 'length' "$RUNNER_TEMP/settings.json") keys"
