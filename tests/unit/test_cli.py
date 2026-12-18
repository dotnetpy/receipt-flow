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
