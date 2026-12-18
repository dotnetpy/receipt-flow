import io
import json

import pytest

from receipt_flow.config import AppEnv
from scripts.app_settings import SettingsFileError, build_app_settings, main

VALID = """
TELEGRAM_BOT_TOKEN=123:token-value
TELEGRAM_WEBHOOK_SECRET=webhook-secret-value
TELEGRAM_INVOICES_CHAT_ID=-1001
TELEGRAM_ERRORS_CHAT_ID=-1002
ODOO_URL=https://odoo.example.invalid
ODOO_DATABASE=db
ODOO_API_KEY=odoo-key-value
ODOO_ENV=test
GEMINI_API_KEY=gemini-key-value
PURCHASE_TAX_MAP=23:5,0:8
COSMOS_KEY=local-only   # managed by Azure: dropped
EXTRACT_PROJECT_SITE=
"""


def test_valid_file_drops_managed_and_empty_keys():
    settings = build_app_settings(VALID, AppEnv.TEST)
    assert settings["PURCHASE_TAX_MAP"] == "23:5,0:8"
    assert "COSMOS_KEY" not in settings
    assert "EXTRACT_PROJECT_SITE" not in settings
    assert len(settings) == 10


@pytest.mark.parametrize(
    ("text", "match"),
    [
        (VALID + "ODOO_URLL=x\n", "unknown settings: ODOO_URLL"),
        (VALID.replace("GEMINI_API_KEY=gemini-key-value", ""), "missing settings: GEMINI_API_KEY"),
        (VALID.replace("-1001", "abc"), "invalid settings: TELEGRAM_INVOICES_CHAT_ID"),
    ],
)
def test_bad_files_name_keys_never_values(text, match):
    with pytest.raises(SettingsFileError, match=match) as err:
        build_app_settings(text, AppEnv.TEST)
    assert "abc" not in str(err.value)
    assert "key-value" not in str(err.value)


@pytest.mark.parametrize("env", [AppEnv.PROD])
def test_odoo_env_must_match_target(env):
    with pytest.raises(SettingsFileError, match="ODOO_ENV must be 'prod'"):
        build_app_settings(VALID, env)


def test_main_prints_json_or_error(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(VALID))
    assert main(["--env", "test"]) == 0
    assert json.loads(capsys.readouterr().out)["ODOO_ENV"] == "test"

    monkeypatch.setattr("sys.stdin", io.StringIO(VALID))
    assert main(["--env", "prod"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "token-value" not in captured.err
