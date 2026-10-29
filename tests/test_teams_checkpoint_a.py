"""Checkpoint A: Teams integration capabilities and Graph client."""

from __future__ import annotations

import os
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.graph.capabilities import (
    GraphCapability,
    deployment_graph_scopes,
    optional_teams_cleanup_graph_scopes,
    optional_teams_graph_scopes,
    scope_for,
)
from mono365.graph.errors import GraphPermissionError
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.graph.auth_mode import AuthProvider
from mono365.teams.destination import TeamsDestination, TeamsDestinationKind
from mono365.teams.integration import discover_operator_self_chat, send_checkpoint_test_message
from mono365.teams.messaging import CHECKPOINT_A_TEST_MESSAGE, TeamsGraphClient
from mono365.teams.discovery import TeamsDestinationDiscoveryStatus


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_optional_teams_scopes_not_in_default_deployment_registration() -> None:
    deployment = {scope.casefold() for scope in deployment_graph_scopes()}
    for scope in optional_teams_graph_scopes():
        assert scope.casefold() not in deployment
    for scope in optional_teams_cleanup_graph_scopes():
        assert scope.casefold() not in deployment


def test_teams_scope_mapping() -> None:
    assert scope_for(GraphCapability.TEAMS_CHAT_MESSAGE_SEND) == "ChatMessage.Send"
    assert scope_for(GraphCapability.TEAMS_CHAT_READ_BASIC) == "Chat.ReadBasic"
    assert scope_for(GraphCapability.TEAMS_CHAT_READWRITE) == "Chat.ReadWrite"


def _session() -> GraphSession:
    return GraphSession(
        "11111111-1111-4111-8111-111111111111",
        "Operator",
        "operator@contoso.com",
        "home",
        frozenset(
            {
                GraphCapability.SIGN_IN,
                GraphCapability.TEAMS_CHAT_MESSAGE_SEND,
                GraphCapability.TEAMS_CHAT_READ_BASIC,
            }
        ),
        __import__("datetime").datetime(2026, 10, 28, 12, 0),
        OperatorIdentity(
            object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            display_name="Operator",
            user_principal_name="operator@contoso.com",
            mail=None,
        ),
        AuthProvider.DEPLOYMENT,
    )


class _FakeResponse:
    def __init__(self, status: int, payload: dict, headers: dict | None = None) -> None:
        self.status_code = status
        self._payload = payload
        self.headers = headers or {}

    def json(self) -> dict:
        return self._payload


class _FakeHttp:
    def __init__(self, responses: list[_FakeResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    def get(self, url: str, **kwargs) -> _FakeResponse:
        self.calls.append(("GET", url))
        return self._responses.pop(0)

    def post(self, url: str, **kwargs) -> _FakeResponse:
        self.calls.append(("POST", url))
        return self._responses.pop(0)


def test_discover_operator_self_chat_with_fake_graph() -> None:
    auth = MagicMock()
    auth.acquire_access_token.return_value = "token"
    http = _FakeHttp(
        [
            _FakeResponse(
                200,
                {
                    "id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                    "userPrincipalName": "operator@contoso.com",
                },
            ),
            _FakeResponse(
                200,
                {
                    "value": [
                        {
                            "id": "19:self@thread.v2",
                            "chatType": "oneOnOne",
                        }
                    ]
                },
            ),
            _FakeResponse(
                200,
                {
                    "value": [
                        {"userId": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"},
                    ]
                },
            ),
        ]
    )
    client = TeamsGraphClient(auth, http=http)
    result = discover_operator_self_chat(client, _session())
    assert result.status is TeamsDestinationDiscoveryStatus.FOUND
    assert result.destination is not None
    assert "self@thread" in result.destination.chat_id
    assert any("/members" in url for _, url in http.calls)


def test_send_checkpoint_test_message_returns_message_id() -> None:
    auth = MagicMock()
    auth.acquire_access_token.return_value = "token"
    http = _FakeHttp(
        [
            _FakeResponse(
                200,
                {"id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"},
            ),
            _FakeResponse(200, {"id": "19:self@thread.v2", "chatType": "oneOnOne"}),
            _FakeResponse(
                200,
                {"value": [{"userId": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"}]},
            ),
            _FakeResponse(
                201,
                {"id": "message-id-123"},
                headers={"request-id": "req-abc"},
            ),
        ]
    )
    client = TeamsGraphClient(auth, http=http)
    destination = TeamsDestination(
        kind=TeamsDestinationKind.OPERATOR_SELF_CHAT,
        chat_id="19:self@thread.v2",
        tenant_id="11111111-1111-4111-8111-111111111111",
        operator_object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        label="My Teams chat",
        verification_summary="verified",
    )
    result = send_checkpoint_test_message(client, destination, _session())
    assert result.graph_result.http_status == 201
    assert result.graph_result.message_id == "message-id-123"
    assert http.calls[-1][0] == "POST"
    assert "/chats/" in http.calls[-1][1] and "/messages" in http.calls[-1][1]


def test_teams_graph_client_maps_permission_errors() -> None:
    auth = MagicMock()
    auth.acquire_access_token.return_value = "token"
    http = _FakeHttp([_FakeResponse(403, {"error": {"code": "Forbidden", "message": "denied"}})])
    client = TeamsGraphClient(auth, http=http)
    with pytest.raises(GraphPermissionError):
        client.get_me_profile()


def test_teams_integration_dialog_shows_dummy_preview(qapp) -> None:
    from mono365.ui.teams_integration_test_dialog import TeamsIntegrationTestDialog
    from mono365.ui.teams_integration_state import TeamsIntegrationController

    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    dialog = TeamsIntegrationTestDialog(
        TeamsIntegrationController(service),
        _session(),
    )
    dialog.show()
    qapp.processEvents()
    assert "No credentials included" in dialog._preview.text()
    assert "Send test message" in dialog._send_button.text()
    dialog.close()
