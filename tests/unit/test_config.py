import pytest


def test_processing_window():
    from receipt_flow.config import processing_window  # noqa: PLC0415
    from receipt_flow.errors import ConfigError  # noqa: PLC0415

    assert processing_window("8-20") == (8, 20)
    with pytest.raises(ConfigError):
        processing_window("20-8")
