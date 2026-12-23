"""Pytest isolation fixtures so local `.env` API keys never leak into offline unit tests."""
from __future__ import annotations

import pytest


_LIVE_API_ENV_VARS = (
    "GEMINI_API_KEY",
    "GEMINI_MODEL",
    "OPENAI_API_KEY",
    "OPENAI_MODEL",
    "DIGIKEY_CLIENT_ID",
    "DIGIKEY_CLIENT_SECRET",
    "MOUSER_API_KEY",
)


@pytest.fixture(autouse=True)
def _isolate_live_api_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent local `.env` credentials from triggering live Cloud/Distributor API calls in unit tests."""
    for var in _LIVE_API_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
