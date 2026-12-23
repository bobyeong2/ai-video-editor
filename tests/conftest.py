"""Shared test isolation fixtures."""

import pytest

from app.logging_config import configure_logging


@pytest.fixture(autouse=True)
def reset_structured_logging(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bind structlog to the current test's capture streams."""

    configure_logging("INFO")
    monkeypatch.setenv("STUDIO_EXTERNAL_WORKER", "1")
