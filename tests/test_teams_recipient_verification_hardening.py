"""Recipient verification hardening regression tests."""

from __future__ import annotations

import os
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.teams.discovery import (
    TeamsDestinationDiscoveryStatus,
    TeamsDiscoveryDiagnostic,
    discover_operator_self_chat,
)
from mono365.teams.integration import TeamsDestinationSessionError, send_checkpoint_test_message
from mono365.teams.membership import MemberVerificationStatus, verify_self_chat_members
from mono365.teams.messaging import TeamsGraphClient, parse_member_page
from mono365.teams.operator_identity import (
    TeamsOperatorIdentityError,
    operator_object_id_from_me_profile,
)
from mono365.teams.destination import TeamsDestination, TeamsDestinationKind
from mono365.ui.teams_integration_state import (
    TeamsDiscoveryMode,
    TeamsDiscoveryRequestContext,
    TeamsIntegrationController,
    _DiscoveryWorkerResult,
)
from mono365.teams.discovery import TeamsDestinationDiscoveryResult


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


class _FakeHttp:
    def __init__(self, responses: list[_FakeResponse]) -> None:
        self._responses = list(responses)

    def get(self, url: str, **kwargs) -> _FakeResponse:
        return self._responses.pop(0)

    def post(self, url: str, **kwargs) -> _FakeResponse:
        return self._responses.pop(0)


def test_parse_member_page_preserves_malformed_entries() -> None:
    members, _next = parse_member_page(
        {"value": [{"userId": "operator-id"}, "not-a-dict", 42]}
    )
    assert len(members) == 3
    result = verify_self_chat_members(members, operator_object_id="operator-id")
    assert result.status is MemberVerificationStatus.REJECTED


def test_missing_me_id_not_substituted_from_session_in_discovery() -> None:
    auth = MagicMock()
    auth.acquire_access_token.return_value = "token"
    http = _FakeHttp(
        [
            _FakeResponse(200, {"userPrincipalName": "operator@contoso.com"}),
        ]
    )
    client = TeamsGraphClient(auth, http=http)
    result = discover_operator_self_chat(client, _session())
    assert result.status is TeamsDestinationDiscoveryStatus.UNSUPPORTED
    assert result.diagnostic is TeamsDiscoveryDiagnostic.SESSION_MISMATCH
    assert "did not return an operator object identifier" in result.detail


def test_missing_me_id_rejected_on_send() -> None:
    session = _session()
    with pytest.raises(TeamsOperatorIdentityError):
        operator_object_id_from_me_profile({"userPrincipalName": "operator@contoso.com"}, session)

    auth = MagicMock()
    auth.acquire_access_token.return_value = "token"
    http = _FakeHttp([_FakeResponse(200, {"userPrincipalName": "operator@contoso.com"})])
    client = TeamsGraphClient(auth, http=http)
    destination = TeamsDestination(
        kind=TeamsDestinationKind.OPERATOR_SELF_CHAT,
        chat_id="19:self@thread.v2",
        tenant_id=session.tenant_id,
        operator_object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        label="My Teams chat",
        verification_summary="verified",
    )
    with pytest.raises(TeamsDestinationSessionError, match="object identifier"):
        send_checkpoint_test_message(client, destination, session)


def test_stale_discovery_context_does_not_restore_destination(qapp) -> None:
    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    controller = TeamsIntegrationController(service)
    stale = TeamsDiscoveryRequestContext(
        token=1,
        mode=TeamsDiscoveryMode.OPERATOR_SELF_CHAT,
    )
    current = TeamsDiscoveryRequestContext(
        token=2,
        mode=TeamsDiscoveryMode.TEST_USER_ONE_TO_ONE,
        test_user_upn="peer@contoso.com",
    )
    current_destination = TeamsDestination(
        kind=TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE,
        chat_id="19:current@thread.v2",
        tenant_id=service.session.tenant_id,
        operator_object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        label="current",
        verification_summary="current",
        peer_object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        peer_user_principal_name="peer@contoso.com",
    )
    controller._active_discovery_context = current
    controller._destination = current_destination
    discovery = TeamsDestinationDiscoveryResult(
        status=TeamsDestinationDiscoveryStatus.FOUND,
        diagnostic=TeamsDiscoveryDiagnostic.NONE,
        destination=TeamsDestination(
            kind=TeamsDestinationKind.OPERATOR_SELF_CHAT,
            chat_id="19:stale@thread.v2",
            tenant_id=service.session.tenant_id,
            operator_object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            label="stale",
            verification_summary="stale",
        ),
        detail="stale",
        chats_examined=1,
    )
    worker = MagicMock()
    controller._discovery_done(
        worker,
        _DiscoveryWorkerResult(context=stale, discovery=discovery),
        1,
    )
    assert controller.verified_destination is current_destination


def test_dialog_clears_destination_when_upn_changes(qapp) -> None:
    from mono365.ui.teams_integration_test_dialog import TeamsIntegrationTestDialog

    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    controller = TeamsIntegrationController(service)
    controller._destination = TeamsDestination(
        kind=TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE,
        chat_id="19:peer@thread.v2",
        tenant_id=service.session.tenant_id,
        operator_object_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        label="verified",
        verification_summary="verified",
        peer_object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        peer_user_principal_name="peer@contoso.com",
    )
    dialog = TeamsIntegrationTestDialog(controller, _session())
    dialog._test_user_mode.setChecked(True)
    dialog._test_user_upn.setText("peer@contoso.com")
    dialog._test_user_upn.setText("other@contoso.com")
    assert controller.verified_destination is None
    assert not dialog._send_button.isEnabled()
    dialog.close()


def test_dialog_operation_failed_shows_unavailable_destination(qapp) -> None:
    from mono365.ui.teams_integration_test_dialog import TeamsIntegrationTestDialog

    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    controller = TeamsIntegrationController(service)
    dialog = TeamsIntegrationTestDialog(controller, _session())
    dialog._destination.setText("Destination: verifying…")
    dialog._send_button.setEnabled(True)
    dialog._on_operation_failed("Microsoft Graph error · HTTP 400")
    assert dialog._destination.text() == "Destination: unavailable."
    assert not dialog._send_button.isEnabled()
    dialog.close()
