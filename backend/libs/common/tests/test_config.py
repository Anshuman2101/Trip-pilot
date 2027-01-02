import pytest

from trippilot_common.config import AppMode, Settings


def test_app_mode_defaults_to_local(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("APP_MODE", raising=False)

    assert Settings(_env_file=None).app_mode is AppMode.LOCAL


def test_app_mode_is_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_MODE", "full")

    assert Settings(_env_file=None).app_mode is AppMode.FULL
