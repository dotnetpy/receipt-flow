"""Turn an environment's dotenv file into the Function App's external settings (JSON).

The deploy workflow keeps one GitHub Environment secret, ``APP_SETTINGS``, with the
content of that environment's ``.env`` (Telegram, Odoo, Gemini, policies). This script
checks it and prints the JSON object passed to ``env.bicep`` as ``externalSettings``:

* keys must be known settings (typos fail instead of being silently ignored);
* values must parse (``Settings`` validation);
* ``ODOO_ENV`` must match the target environment, so a test deploy never points at
  the production Odoo (and the reverse);
* Azure-managed keys (Cosmos, Blob, Document Intelligence, ``APP_ENV``) are dropped:
  Bicep sets them from the deployed resources.

Usage::

    uv run python -m scripts.app_settings --env test < .env.test > settings.json

Values are never printed to stderr or logs.
"""

import argparse
import io
import json
import sys
from collections.abc import Mapping

from dotenv import dotenv_values
from pydantic import ValidationError

from receipt_flow.config import AppEnv, Settings

MANAGED_BY_AZURE = frozenset(
    {
        "APP_ENV",
        "COSMOS_ENDPOINT",
        "COSMOS_KEY",
        "COSMOS_DATABASE",
        "BLOB_CONNECTION_STRING",
        "DOCINTEL_ENDPOINT",
        "DOCINTEL_KEY",
    }
)
REQUIRED = ("TELEGRAM_BOT_TOKEN", "TELEGRAM_WEBHOOK_SECRET", "TELEGRAM_INVOICES_CHAT_ID",
            "TELEGRAM_ERRORS_CHAT_ID", "ODOO_URL", "ODOO_DATABASE", "ODOO_API_KEY",
            "ODOO_ENV", "GEMINI_API_KEY")  # fmt: skip


class SettingsFileError(ValueError):
    """The dotenv content cannot become app settings (message holds no values)."""


def build_app_settings(dotenv_text: str, env: AppEnv) -> dict[str, str]:
    """Validate dotenv content and return the external app settings.

    Args:
        dotenv_text: Content of the environment's ``.env``.
        env: Target environment.

    Returns:
        Setting name → value, without empty or Azure-managed keys.

    Raises:
        SettingsFileError: Unknown keys, missing or invalid values, or a mismatched
            ``ODOO_ENV``. Messages name keys only, never values.
    """
    raw = dotenv_values(stream=io.StringIO(dotenv_text))
    values = {key.upper(): (value or "").strip() for key, value in raw.items()}
    known = {name.upper() for name in Settings.model_fields}
    if unknown := sorted(set(values) - known):
        msg = f"unknown settings: {', '.join(unknown)}"
        raise SettingsFileError(msg)
    settings = {k: v for k, v in values.items() if v and k not in MANAGED_BY_AZURE}
    if missing := [key for key in REQUIRED if key not in settings]:
        msg = f"missing settings: {', '.join(missing)}"
        raise SettingsFileError(msg)
    if settings["ODOO_ENV"] != env.value:
        msg = f"ODOO_ENV must be {env.value!r} for the {env.value} environment"
        raise SettingsFileError(msg)
    _validate(settings, env)
    return settings


def _validate(settings: Mapping[str, str], env: AppEnv) -> None:
    fields = {key.lower(): value for key, value in settings.items()}
    try:
        Settings.model_validate({**fields, "app_env": env.value})
    except ValidationError as err:
        bad = sorted({str(e["loc"][0]).upper() for e in err.errors() if e["loc"]})
        msg = f"invalid settings: {', '.join(bad)}"
        raise SettingsFileError(msg) from None


def main(argv: list[str] | None = None) -> int:
    """Read dotenv from stdin, print JSON to stdout."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env", type=AppEnv, choices=list(AppEnv), required=True)
    args = parser.parse_args(argv)
    try:
        result = build_app_settings(sys.stdin.read(), args.env)
    except SettingsFileError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
