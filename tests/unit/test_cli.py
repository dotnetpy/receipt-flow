import pytest

from receipt_flow import __version__
from receipt_flow.cli import main


def test_main_without_arguments_prints_help_and_succeeds(capsys: pytest.CaptureFixture[str]):
    exit_code = main([])

    assert exit_code == 0
    assert "receipt-flow" in capsys.readouterr().out


def test_version_flag_prints_package_version(capsys: pytest.CaptureFixture[str]):
    with pytest.raises(SystemExit) as exc_info:
        main(["--version"])

    assert exc_info.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_dry_run_exercises_every_path(capsys: pytest.CaptureFixture[str]):
    assert main(["run", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "posted=3 errors=2 ignored=2" in out
    assert "{'qr': 1, 'docintel': 1, 'gemini': 1}" in out
    assert "Relatório diário" in out


def test_real_run_reports_missing_settings(monkeypatch, capsys: pytest.CaptureFixture[str]):
    monkeypatch.chdir("/")  # no .env picked up
    for name in ("TELEGRAM_BOT_TOKEN", "ODOO_URL", "GEMINI_MODEL"):
        monkeypatch.delenv(name, raising=False)
    assert main(["run"]) == 1
    assert "missing settings: TELEGRAM_BOT_TOKEN" in capsys.readouterr().err
