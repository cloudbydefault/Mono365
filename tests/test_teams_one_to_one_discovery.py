"""Teams Checkpoint A one-to-one test user discovery."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import GraphPermissionError
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.teams.discovery import (
    TeamsDestinationDiscoveryStatus,
    TeamsDiscoveryDiagnostic,
    discover_test_user_one_to_one_chat,
)
from mono365.teams.integration import TeamsDestinationSessionError, send_checkpoint_test_message
from mono365.teams.messaging import TeamsGraphClient
from mono365.ui.teams_integration_state import TeamsIntegrationController


def _session() -> GraphSession:
    return GraphSession(
        "11111111-1111-4111-8111-111111111111",
        "Operator",
        "operator@contoso.com",
        "home",
        frozenset(
            {
                GraphCapability.SIGN_IN,
                GraphCapability.USERS_READ,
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


def test_discover_one_to_one_with_existing_conversation() -> None:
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
                            "id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                            "displayName": "Test User",
                            "userPrincipalName": "test.user@contoso.com",
                            "userType": "Member",
                        }
                    ]
                },
            ),
            _FakeResponse(
                200,
                {
                    "value": [
                        {"id": "19:peer@thread.v2", "chatType": "oneOnOne"},
                    ]
                },
            ),
            _FakeResponse(
                200,
                {
                    "value": [
                        {"userId": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"},
                        {"userId": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"},
                    ]
                },
            ),
        ]
    )
    client = TeamsGraphClient(auth, http=http)
    result = discover_test_user_one_to_one_chat(
        client,
        _session(),
        test_user_upn="test.user@contoso.com",
    )
    assert result.status is TeamsDestinationDiscoveryStatus.FOUND
    assert result.destination is not None
    assert result.destination.peer_user_principal_name == "test.user@contoso.com"


def test_discover_one_to_one_missing_conversation() -> None:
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
                            "id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                            "userPrincipalName": "test.user@contoso.com",
                            "userType": "Member",
                        }
                    ]
                },
            ),
            _FakeResponse(200, {"value": []}),
        ]
    )
    client = TeamsGraphClient(auth, http=http)
    result = discover_test_user_one_to_one_chat(
        client,
        _session(),
        test_user_upn="test.user@contoso.com",
    )
    assert result.diagnostic is TeamsDiscoveryDiagnostic.CONVERSATION_NOT_FOUND
    assert "Create the chat manually" in result.detail


def test_discover_rejects_extra_participant_in_one_to_one() -> None:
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
                            "id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                            "userPrincipalName": "test.user@contoso.com",
                            "userType": "Member",
                        }
                    ]
                },
            ),
            _FakeResponse(
                200,
                {"value": [{"id": "19:peer@thread.v2", "chatType": "oneOnOne"}]},
            ),
            _FakeResponse(
                200,
                {
                    "value": [
                        {"userId": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"},
                        {"userId": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"},
                        {"userId": "cccccccc-cccc-4ccc-8ccc-cccccccccccc"},
                    ]
                },
            ),
        ]
    )
    client = TeamsGraphClient(auth, http=http)
    result = discover_test_user_one_to_one_chat(
        client,
        _session(),
        test_user_upn="test.user@contoso.com",
    )
    assert result.diagnostic is TeamsDiscoveryDiagnostic.CONVERSATION_NOT_FOUND


def test_partial_member_pagination_not_verified() -> None:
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
                {"value": [{"id": "19:self@thread.v2", "chatType": "oneOnOne"}]},
            ),
            _FakeResponse(
                200,
                {
                    "value": [{"userId": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"}],
                    "@odata.nextLink": "https://graph.microsoft.com/v1.0/chats/19:self@thread.v2/members?$skiptoken=abc",
                },
            ),
        ]
    )
    client = TeamsGraphClient(auth, http=http, max_member_pages=1)
    from mono365.teams.discovery import discover_operator_self_chat

    result = discover_operator_self_chat(client, _session())
    assert result.diagnostic is TeamsDiscoveryDiagnostic.PAGINATION_LIMIT_REACHED


def test_authorization_failure_diagnostic() -> None:
    auth = MagicMock()
    auth.acquire_access_token.return_value = "token"

    class _ForbiddenHttp:
        def get(self, url: str, **kwargs) -> _FakeResponse:
            if url.endswith("/v1.0/me") or url.endswith("/me"):
                return _FakeResponse(
                    200,
                    {
                        "id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                        "userPrincipalName": "operator@contoso.com",
                    },
                )
            if "/me/chats" in url:
                return _FakeResponse(
                    403,
                    {"error": {"code": "Forbidden", "message": "denied"}},
                )
            raise AssertionError(url)

        def post(self, url: str, **kwargs) -> _FakeResponse:
            raise AssertionError(url)

    client = TeamsGraphClient(auth, http=_ForbiddenHttp())
    from mono365.teams.discovery import discover_operator_self_chat

    result = discover_operator_self_chat(client, _session())
    assert result.diagnostic is TeamsDiscoveryDiagnostic.AUTHORIZATION_FAILURE


def test_controller_blocks_duplicate_send(qapp) -> None:
    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    controller = TeamsIntegrationController(service)
    controller._send_in_flight = True
    with pytest.raises(ValueError, match="already in progress"):
        controller.send_test_message()


def test_send_revalidates_one_to_one_membership() -> None:
    auth = MagicMock()
    auth.acquire_access_token.return_value = "token"
    http = _FakeHttp(
        [
            _FakeResponse(200, {"id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"}),
            _FakeResponse(200, {"id": "19:peer@thread.v2", "chatType": "oneOnOne"}),
            _FakeResponse(
                200,
                {
                    "value": [
                        {"userId": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"},
                        {"userId": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"},
                        {"userId": "cccccccc-cccc-4ccc-8ccc-cccccccccccc"},
                    ]
                },
            ),
        ]
    )
    client = TeamsGraphClient(auth, http=http)
    from mono365.teams.destination import TeamsDestination, TeamsDestinationKind

    destination = TeamsDestination(
        kind=TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE,
        chat_id="19:peer@thread.v2",
        tenant_id="11111111-1111-4111-8111-111111111111",
        operator_object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        label="1:1",
        verification_summary="verified",
        peer_object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        peer_user_principal_name="test.user@contoso.com",
    )
    with pytest.raises(TeamsDestinationSessionError):
        send_checkpoint_test_message(client, destination, _session())
