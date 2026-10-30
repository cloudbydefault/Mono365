"""Microsoft Graph chat members API compatibility."""

from __future__ import annotations

from unittest.mock import MagicMock

from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.teams.discovery import (
    TeamsDestinationDiscoveryStatus,
    discover_test_user_one_to_one_chat,
)
from mono365.teams.messaging import TeamsGraphClient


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
    def __init__(self, status: int, payload: dict) -> None:
        self.status_code = status
        self._payload = payload
        self.headers: dict[str, str] = {}

    def json(self) -> dict:
        return self._payload


class _RecordingHttp:
    def __init__(self, responses: list[_FakeResponse]) -> None:
        self._responses = list(responses)
        self.get_calls: list[tuple[str, dict]] = []

    def get(self, url: str, **kwargs) -> _FakeResponse:
        self.get_calls.append((url, kwargs))
        return self._responses.pop(0)

    def post(self, url: str, **kwargs) -> _FakeResponse:
        raise AssertionError(f"Unexpected POST {url}")


def test_list_chat_members_initial_request_has_no_odata_query_params() -> None:
    auth = MagicMock()
    auth.acquire_access_token.return_value = "token"
    http = _RecordingHttp(
        [
            _FakeResponse(
                200,
                {"value": [{"userId": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"}]},
            )
        ]
    )
    client = TeamsGraphClient(auth, http=http)
    result = client.list_chat_members("19:chat@thread.v2")
    assert result.complete is True
    assert len(result.items) == 1
    assert len(http.get_calls) == 1
    _url, kwargs = http.get_calls[0]
    assert "/members" in _url
    params = kwargs.get("params") or {}
    assert "$top" not in params
    assert "$filter" not in params
    assert "$select" not in params


def test_one_to_one_discovery_succeeds_with_authoritative_two_member_list() -> None:
    auth = MagicMock()
    auth.acquire_access_token.return_value = "token"
    http = _RecordingHttp(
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
    discovery = discover_test_user_one_to_one_chat(
        client,
        _session(),
        test_user_upn="test.user@contoso.com",
    )
    assert discovery.status is TeamsDestinationDiscoveryStatus.FOUND
    assert discovery.destination is not None
    member_calls = [
        call for call in http.get_calls if "/members" in call[0] and "skiptoken" not in call[0].casefold()
    ]
    assert len(member_calls) == 1
    _url, kwargs = member_calls[0]
    params = kwargs.get("params") or {}
    assert "$top" not in params
