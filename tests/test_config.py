import pytest
from pydantic import SecretStr, ValidationError

from app.config import AppSettings


def test_settings_mask_api_key() -> None:
    settings = AppSettings(llm_api_key="local-test-secret")

    assert isinstance(settings.llm_api_key, SecretStr)
    assert str(settings.llm_api_key) == "**********"
    assert "local-test-secret" not in repr(settings)
    assert "local-test-secret" not in settings.model_dump_json()


def test_settings_validate_log_level() -> None:
    with pytest.raises(ValidationError):
        AppSettings(log_level="TRACE")


def test_settings_reject_blank_api_key() -> None:
    with pytest.raises(ValidationError):
        AppSettings(llm_api_key="   ")
