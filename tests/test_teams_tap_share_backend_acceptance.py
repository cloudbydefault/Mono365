"""Production-path integration tests for Teams TAP sharing (real TeamsGraphClient)."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from unittest.mock import MagicMock
from urllib.parse import quote

import pytest
import requests

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GRAPH_BASE_URL
from mono365.graph.errors import GraphPermissionError, GraphRequestError
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.teams.destination import TeamsDestination, TeamsDestinationKind
from mono365.teams.tap_sharing import TeamsTapShareSendResult, send_tap_share_message
from mono365.teams.tap_sharing_policy import (
    TeamsTapSharingPolicyError,
    real_tap_teams_transmission_allowed,
)
from mono365.teams.messaging import TeamsGraphClient

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
PEER = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
CHAT_ID = "19:peer@thread.v2"
NOW = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)
SYNTH_ALPHA = "SYNTH-BACKEND-ALPHA-11"
SYNTH_BETA = "SYNTH-BACKEND-BETA-22"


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
        self.calls: list[tuple[str, str, dict]] = []

    def get(self, url: str, **kwargs) -> _FakeResponse:
        self.calls.append(("GET", url, kwargs))
        if not self._responses:
            raise AssertionError(f"Unexpected GET {url}")
        return self._responses.pop(0)

    def post(self, url: str, **kwargs) -> _FakeResponse:
        self.calls.append(("POST", url, kwargs))
        if not self._responses:
            raise AssertionError(f"Unexpected POST {url}")
        return self._responses.pop(0)


class _PreflightThenPostHttp:
    """Serve fixed GET preflight responses, then delegate POST behavior."""

    def __init__(
        self,
        *,
        preflight: list[_FakeResponse],
        post_handler,
    ) -> None:
        self._preflight = list(preflight)
        self._post_handler = post_handler
        self.calls: list[tuple[str, str, dict]] = []

    def get(self, url: str, **kwargs) -> _FakeResponse:
        self.calls.append(("GET", url, kwargs))
        if not self._preflight:
            raise AssertionError(f"Unexpected GET {url}")
        return self._preflight.pop(0)

    def post(self, url: str, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return self._post_handler(url, kwargs)


def _session() -> GraphSession:
    return GraphSession(
        TENANT,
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
        NOW,
        OperatorIdentity(
            object_id=OPERATOR,
            display_name="Operator",
            user_principal_name="operator@contoso.com",
            mail=None,
        ),
        AuthProvider.DEPLOYMENT,
    )


def _destination() -> TeamsDestination:
    return TeamsDestination(
        kind=TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE,
        chat_id=CHAT_ID,
        tenant_id=TENANT,
        operator_object_id=OPERATOR,
        label="Verified coworker one-to-one chat",
        verification_summary="Synthetic verified destination",
        peer_object_id=PEER,
        peer_user_principal_name="coworker@contoso.com",
    )


def _tap_bundle() -> tuple[EphemeralCredential, ...]:
    expires = datetime(2099, 6, 1, tzinfo=timezone.utc)
    return (
        EphemeralCredential(
            operation_id="op-alpha",
            target_object_id=PEER,
            target_upn="alpha@contoso.com",
            target_display_name="Alpha",
            kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
            secret_value=SYNTH_ALPHA,
            expires_at=expires,
            is_usable_once=True,
        ),
        EphemeralCredential(
            operation_id="op-beta",
            target_object_id="cccccccc-cccc-4ccc-8ccc-cccccccccccc",
            target_upn="beta@contoso.com",
            target_display_name="Beta",
            kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
            secret_value=SYNTH_BETA,
            expires_at=expires,
            is_usable_once=False,
        ),
    )


def _coworker_preflight() -> list[_FakeResponse]:
    return [
        _FakeResponse(
            200,
            {
                "id": OPERATOR,
                "displayName": "Operator",
                "userPrincipalName": "operator@contoso.com",
            },
        ),
        _FakeResponse(200, {"id": CHAT_ID, "chatType": "oneOnOne"}),
        _FakeResponse(
            200,
            {
                "value": [
                    {"userId": OPERATOR},
                    {"userId": PEER},
                ]
            },
        ),
    ]


def _graph_client(http) -> TeamsGraphClient:
    auth = MagicMock()
    auth.acquire_access_token.return_value = "synthetic-token"
    return TeamsGraphClient(auth, http=http)


@pytest.fixture
def authorize_tap_sharing(monkeypatch) -> None:
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_APPROVED", "1")
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", TENANT)


def test_real_tap_transmission_disabled_without_env(monkeypatch) -> None:
    monkeypatch.delenv("MONO365_TEAMS_TAP_SHARING_APPROVED", raising=False)
    monkeypatch.delenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", raising=False)
    assert not real_tap_teams_transmission_allowed(_session())
    auth = MagicMock()
    client = TeamsGraphClient(auth, http=_FakeHttp([]))
    with pytest.raises(TeamsTapSharingPolicyError):
        send_tap_share_message(client, _destination(), _session(), _tap_bundle())


def test_send_tap_share_message_success_via_real_graph_client(
    authorize_tap_sharing,
    caplog,
) -> None:
    caplog.set_level(logging.INFO, logger="mono365.teams.messaging")
    http = _FakeHttp(
        _coworker_preflight()
        + [
            _FakeResponse(
                201,
                {"id": "graph-message-id-42"},
                headers={"request-id": "req-backend-1"},
            ),
        ]
    )
    client = _graph_client(http)
    destination = _destination()
    session = _session()

    result = send_tap_share_message(
        client,
        destination,
        session,
        _tap_bundle(),
    )

    assert isinstance(result, TeamsTapShareSendResult)
    assert result.destination is destination
    assert result.tap_count == 2
    assert result.graph_result.http_status == 201
    assert result.graph_result.message_id == "graph-message-id-42"
    assert result.graph_result.request_id == "req-backend-1"
    assert "HTTP 201" in result.delivery_note

    post_calls = [call for call in http.calls if call[0] == "POST"]
    assert len(post_calls) == 1
    method, post_url, post_kwargs = post_calls[0]
    assert method == "POST"
    encoded_chat = quote(CHAT_ID, safe="")
    assert post_url == f"{GRAPH_BASE_URL}/chats/{encoded_chat}/messages"
    body = post_kwargs["json"]["body"]["content"]
    assert "alpha@contoso.com" in body
    assert SYNTH_ALPHA in body
    assert "beta@contoso.com" in body
    assert SYNTH_BETA in body
    assert body.index("alpha@contoso.com") < body.index(SYNTH_ALPHA)
    assert body.index("beta@contoso.com") < body.index(SYNTH_BETA)
    assert SYNTH_ALPHA not in caplog.text
    assert SYNTH_BETA not in caplog.text
    assert repr(result).find("SYNTH") == -1


def test_send_tap_share_message_http_403_via_real_graph_client(
    authorize_tap_sharing,
) -> None:
    http = _FakeHttp(
        _coworker_preflight()
        + [
            _FakeResponse(
                403,
                {"error": {"code": "Forbidden", "message": "Access denied"}},
                headers={"request-id": "req-forbidden"},
            ),
        ]
    )
    client = _graph_client(http)
    with pytest.raises(GraphPermissionError) as exc_info:
        send_tap_share_message(
            client,
            _destination(),
            _session(),
            _tap_bundle(),
        )
    assert SYNTH_ALPHA not in str(exc_info.value)
    assert sum(1 for method, _, _ in http.calls if method == "POST") == 1


def test_send_tap_share_message_network_timeout_is_delivery_uncertain(
    authorize_tap_sharing,
) -> None:
    post_calls = 0

    def post_handler(url: str, kwargs: dict):
        nonlocal post_calls
        post_calls += 1
        raise requests.Timeout("timed out")

    http = _PreflightThenPostHttp(
        preflight=_coworker_preflight(),
        post_handler=post_handler,
    )
    client = _graph_client(http)
    with pytest.raises(GraphRequestError) as exc_info:
        send_tap_share_message(
            client,
            _destination(),
            _session(),
            _tap_bundle(),
        )
    assert "Delivery uncertain" in str(exc_info.value)
    assert SYNTH_ALPHA not in str(exc_info.value)
    assert post_calls == 1


def test_send_tap_share_message_http_201_missing_message_id(
    authorize_tap_sharing,
) -> None:
    http = _FakeHttp(
        _coworker_preflight()
        + [
            _FakeResponse(201, {}, headers={"request-id": "req-no-id"}),
        ]
    )
    client = _graph_client(http)
    with pytest.raises(GraphRequestError) as exc_info:
        send_tap_share_message(
            client,
            _destination(),
            _session(),
            _tap_bundle(),
        )
    assert "message identifier" in str(exc_info.value).casefold()
    assert SYNTH_ALPHA not in str(exc_info.value)
    assert sum(1 for method, _, _ in http.calls if method == "POST") == 1
