"""MSAL and HTTP client contract tests for Teams export auth."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
import requests

from mono365.teams.export.auth.client_credentials import (
    TimeoutRequestsSession,
    TeamsExportClientCredentialsProvider,
)
from tests.test_teams_export_deployment import EXPORT_CLIENT, TENANT


def test_timeout_session_applies_default_without_recursion(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_send(self, request, **kwargs):
        captured.update(kwargs)
        response = MagicMock()
        response.status_code = 200
        return response

    monkeypatch.setattr(requests.Session, "send", fake_send, raising=False)
    session = TimeoutRequestsSession(12.5)
    session.request("GET", "https://example.test")
    assert captured.get("timeout") == 12.5


def test_confidential_factory_receives_enable_pii_log_false() -> None:
    seen: dict[str, object] = {}

    def factory(**kwargs):
        seen.update(kwargs)
        app = MagicMock()
        app.acquire_token_for_client.return_value = {"access_token": "tok"}
        return app

    provider = TeamsExportClientCredentialsProvider(
        tenant_id=TENANT,
        client_id=EXPORT_CLIENT,
        client_secret="secret",
        app_factory=factory,
    )
    provider.acquire_token()
    assert seen.get("enable_pii_log") is False
    assert isinstance(seen.get("http_client"), TimeoutRequestsSession)