"""Checkpoint A security corrections and regression tests."""

from __future__ import annotations

import importlib
import os
from unittest.mock import MagicMock, patch

import pytest
import requests

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import GraphNetworkError, GraphRequestError
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.teams.destination import TeamsDestination, TeamsDestinationKind
from mono365.teams.integration import (
    TeamsDestinationSessionError,
    discover_operator_self_chat,
    destination_matches_session,
    send_checkpoint_test_message,
)
from mono365.teams.messaging import (
    CHECKPOINT_A_TEST_MESSAGE,
    TeamsGraphClient,
    safe_graph_url_from_next_link,
)
from mono365.teams.membership import MemberVerificationStatus, verify_self_chat_members
from mono365.ui.main_window import MainWindow


def _session(*, tenant: str = "11111111-1111-4111-8111-111111111111") -> GraphSession:
    return GraphSession(
        tenant,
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


def test_main_window_imports_deployment_setup_dialog() -> None:
    module = importlib.import_module("mono365.ui.main_window")
    assert getattr(module, "DeploymentSetupDialog", None) is not None


def test_open_deployment_setup_opens_dialog(qapp) -> None:
    window = MainWindow.__new__(MainWindow)
    window._deployment = MagicMock()
    window._deployment_store = MagicMock()
    window._graph_controller = MagicMock()
    window._graph_controller.service.connection.session = MagicMock()
    window._settings_view = MagicMock()
    window._exchange_controller = MagicMock()
    window._apply_deployment = MagicMock()
    window._handle_deployment_reconnect = MagicMock()
    opened: list[object] = []

    class _FakeDialog:
        DialogCode = type("DC", (), {"Accepted": 1, "Rejected": 0})

        def __init__(
            self, deployment, parent, graph_connected=False, teams_export_config=None, **_: object
        ) -> None:
            opened.append(self)
            self.deployment = None
            self.reconnect_requested = MagicMock()

        def exec(self) -> int:
            return self.DialogCode.Rejected

    with patch("mono365.ui.main_window.DeploymentSetupDialog", _FakeDialog):
        window._open_deployment_setup()
    assert len(opened) == 1


def test_incomplete_expand_membership_not_trusted_without_authoritative_members() -> None:
    expanded_only = verify_self_chat_members(
        ({"id": "opaque-id-only"},),
        operator_object_id="operator-id",
    )
    assert expanded_only.status is MemberVerificationStatus.REJECTED
    authoritative = verify_self_chat_members(
        ({"userId": "operator-id"},),
        operator_object_id="operator-id",
    )
    assert authoritative.status is MemberVerificationStatus.VERIFIED


def test_unsafe_graph_pagination_url_rejected() -> None:
    with pytest.raises(ValueError, match="HTTPS"):
        safe_graph_url_from_next_link("http://evil.example/v1.0/me/chats")
    with pytest.raises(ValueError, match="host is not trusted"):
        safe_graph_url_from_next_link("https://evil.example/v1.0/me/chats")
    with pytest.raises(ValueError, match="unexpected"):
        safe_graph_url_from_next_link(
            "https://graph.microsoft.com/v1.0/users/me/messages"
        )


def test_safe_graph_pagination_rebuilds_trusted_url() -> None:
    url = safe_graph_url_from_next_link(
        "https://graph.microsoft.com/v1.0/me/chats?$skiptoken=abc"
    )
    assert url == "https://graph.microsoft.com/v1.0/me/chats?$skiptoken=abc"


def test_get_me_uses_sign_in_capability() -> None:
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
            )
        ]
    )
    client = TeamsGraphClient(auth, http=http)
    client.get_me_profile()
    auth.acquire_access_token.assert_called_with(frozenset({GraphCapability.SIGN_IN}))


def test_stale_destination_rejected_before_send() -> None:
    session = _session()
    destination = TeamsDestination(
        kind=TeamsDestinationKind.OPERATOR_SELF_CHAT,
        chat_id="19:self@thread.v2",
        tenant_id="22222222-2222-4222-8222-222222222222",
        operator_object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        label="My Teams chat",
        verification_summary="verified",
    )
    with pytest.raises(TeamsDestinationSessionError):
        destination_matches_session(destination, session)


def test_session_operator_mismatch_rejected() -> None:
    session = _session()
    destination = TeamsDestination(
        kind=TeamsDestinationKind.OPERATOR_SELF_CHAT,
        chat_id="19:self@thread.v2",
        tenant_id=session.tenant_id,
        operator_object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        label="My Teams chat",
        verification_summary="verified",
    )
    with pytest.raises(TeamsDestinationSessionError):
        destination_matches_session(destination, session)


def test_send_checkpoint_rejects_non_dummy_payload_via_client() -> None:
    auth = MagicMock()
    client = TeamsGraphClient(auth, http=_FakeHttp([]))
    destination = TeamsDestination(
        kind=TeamsDestinationKind.OPERATOR_SELF_CHAT,
        chat_id="19:self@thread.v2",
        tenant_id="11111111-1111-4111-8111-111111111111",
        operator_object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        label="My Teams chat",
        verification_summary="verified",
    )
    with pytest.raises(ValueError, match="dummy payload"):
        client.send_teams_chat_text_message(
            destination,
            content=CHECKPOINT_A_TEST_MESSAGE,
            checkpoint_only=False,
        )


def _send_preflight_responses(
    *,
    chat_type: str = "oneOnOne",
) -> list[_FakeResponse]:
    return [
        _FakeResponse(200, {"id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"}),
        _FakeResponse(200, {"id": "19:self@thread.v2", "chatType": chat_type}),
        _FakeResponse(
            200,
            {"value": [{"userId": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"}]},
        ),
    ]


def test_post_body_contains_only_checkpoint_dummy_message() -> None:
    auth = MagicMock()
    auth.acquire_access_token.return_value = "token"
    http = _FakeHttp(
        _send_preflight_responses()
        + [
            _FakeResponse(201, {"id": "message-id-123"}, headers={"request-id": "req"}),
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
    assert result.graph_result.message_id == "message-id-123"
    post_call = http.calls[-1]
    assert post_call[0] == "POST"
    body = post_call[2]["json"]
    assert body["body"]["content"] == CHECKPOINT_A_TEST_MESSAGE


def test_http_201_missing_message_id_raises() -> None:
    auth = MagicMock()
    auth.acquire_access_token.return_value = "token"
    http = _FakeHttp(
        _send_preflight_responses()
        + [
            _FakeResponse(201, {}, headers={"request-id": "req"}),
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
    with pytest.raises(GraphRequestError, match="message identifier"):
        send_checkpoint_test_message(client, destination, _session())
    assert sum(1 for method, _, _ in http.calls if method == "POST") == 1


def test_post_timeout_does_not_retry() -> None:
    auth = MagicMock()
    auth.acquire_access_token.return_value = "token"

    class _TimeoutHttp:
        calls = 0

        def post(self, url: str, **kwargs) -> _FakeResponse:
            self.calls += 1
            raise requests.Timeout("timed out")

        def get(self, url: str, **kwargs) -> _FakeResponse:
            raise AssertionError("GET not expected")

    http = _TimeoutHttp()
    client = TeamsGraphClient(auth, http=http)
    destination = TeamsDestination(
        kind=TeamsDestinationKind.OPERATOR_SELF_CHAT,
        chat_id="19:self@thread.v2",
        tenant_id="11111111-1111-4111-8111-111111111111",
        operator_object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        label="My Teams chat",
        verification_summary="verified",
    )
    with pytest.raises(GraphNetworkError):
        client.send_checkpoint_test_message(destination)
    assert http.calls == 1


def test_malicious_chat_list_pagination_not_followed() -> None:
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
                    "value": [],
                    "@odata.nextLink": "https://evil.example/v1.0/me/chats",
                },
            ),
        ]
    )
    client = TeamsGraphClient(auth, http=http)
    with pytest.raises(ValueError, match="host is not trusted"):
        discover_operator_self_chat(client, _session())
    assert len(http.calls) == 2


def test_membership_change_before_send_rejected() -> None:
    auth = MagicMock()
    auth.acquire_access_token.return_value = "token"
    http = _FakeHttp(
        [
            _FakeResponse(200, {"id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"}),
            _FakeResponse(200, {"id": "19:self@thread.v2", "chatType": "oneOnOne"}),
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
    destination = TeamsDestination(
        kind=TeamsDestinationKind.OPERATOR_SELF_CHAT,
        chat_id="19:self@thread.v2",
        tenant_id="11111111-1111-4111-8111-111111111111",
        operator_object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        label="My Teams chat",
        verification_summary="verified",
    )
    with pytest.raises(TeamsDestinationSessionError, match="membership changed"):
        send_checkpoint_test_message(client, destination, _session())
