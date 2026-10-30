"""Checkpoint B: Share TAPs via Teams UI and policy tests."""

from __future__ import annotations

import logging
import os
from datetime import datetime
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QPushButton

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.teams.tap_message import format_tap_teams_message, shareable_tap_credentials
from mono365.teams.tap_sharing_policy import (
    TeamsTapSharingPolicyError,
    real_tap_teams_transmission_allowed,
    require_real_tap_teams_transmission_allowed,
)
from mono365.ui.credential_result import CredentialCreatedDialog
from mono365.ui.teams_tap_share_dialog import TeamsTapShareDialog
from mono365.ui.teams_tap_share_state import TeamsTapShareController

SYNTHETIC_SECRET = "SYNTH-AAAA-BBBB-CCCC"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TENANT = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 10, 30, 12, 0)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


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


def _tap(**kwargs) -> EphemeralCredential:
    defaults = {
        "operation_id": "op-tap",
        "target_object_id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        "target_upn": "user@contoso.com",
        "target_display_name": "User",
        "kind": EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
        "secret_value": SYNTHETIC_SECRET,
        "expires_at": NOW,
        "is_usable_once": True,
    }
    defaults.update(kwargs)
    return EphemeralCredential(**defaults)


def _password() -> EphemeralCredential:
    return EphemeralCredential(
        operation_id="op-pw",
        target_object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        target_upn="user@contoso.com",
        target_display_name="User",
        kind=EphemeralCredentialKind.PASSWORD,
        secret_value="Password123!",
    )


def test_share_button_only_for_successful_taps(qapp) -> None:
    dialog = CredentialCreatedDialog((_password(),))
    assert not any(
        button.text() == "Share via Teams" for button in dialog.findChildren(QPushButton)
    )
    dialog.close()
    service = MagicMock()
    service.session = _session()
    dialog = CredentialCreatedDialog(
        (_tap(), _password(), _tap(target_upn="two@contoso.com", secret_value="")),
        qapp.activeWindow(),
        graph_session_service=service,
    )
    share_buttons = [
        button
        for button in dialog.findChildren(QPushButton)
        if button.text() == "Share via Teams"
    ]
    assert len(share_buttons) == 1
    dialog.close()


def test_shareable_tap_credentials_exclude_password_and_empty(qapp) -> None:
    bundle = (_tap(), _password(), _tap(secret_value=""), _tap(target_upn="b@contoso.com"))
    shareable = shareable_tap_credentials(bundle)
    assert len(shareable) == 2
    assert all(item.kind is EphemeralCredentialKind.TEMPORARY_ACCESS_PASS for item in shareable)


def test_format_tap_message_pairs_upn_and_tap(qapp) -> None:
    message = format_tap_teams_message(
        (
            _tap(target_upn="alpha@contoso.com", secret_value="TAP-ALPHA"),
            _tap(target_upn="beta@contoso.com", secret_value="TAP-BETA"),
        )
    )
    assert "alpha@contoso.com" in message
    assert "TAP-ALPHA" in message
    assert "beta@contoso.com" in message
    assert "TAP-BETA" in message


def test_real_transmission_denied_by_default(monkeypatch) -> None:
    monkeypatch.delenv("MONO365_TEAMS_TAP_SHARING_APPROVED", raising=False)
    assert not real_tap_teams_transmission_allowed()
    with pytest.raises(TeamsTapSharingPolicyError):
        require_real_tap_teams_transmission_allowed()


def test_upn_change_invalidates_tap_share_destination(qapp) -> None:
    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    dialog = TeamsTapShareDialog((_tap(),), service, _session())
    dialog._controller._destination = MagicMock()
    dialog._coworker_upn.setText("peer@contoso.com")
    dialog._coworker_upn.setText("other@contoso.com")
    assert dialog._controller.verified_destination is None
    assert not dialog._send_button.isEnabled()
    dialog.close()


def test_duplicate_send_blocked(qapp) -> None:
    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    controller = TeamsTapShareController(service, (_tap(),))
    controller._send_in_flight = True
    with pytest.raises(ValueError, match="already in progress"):
        controller.send_taps()


def test_format_tap_message_not_logged(caplog, qapp) -> None:
    caplog.set_level(logging.INFO)
    secret = "LOG-SHOULD-NOT-APPEAR-12345"
    format_tap_teams_message((_tap(secret_value=secret),))
    assert secret not in caplog.text


def test_send_button_disabled_when_transmission_not_approved(qapp, monkeypatch) -> None:
    from mono365.teams.destination import TeamsDestination, TeamsDestinationKind
    from mono365.teams.discovery import (
        TeamsDestinationDiscoveryResult,
        TeamsDestinationDiscoveryStatus,
        TeamsDiscoveryDiagnostic,
    )

    monkeypatch.delenv("MONO365_TEAMS_TAP_SHARING_APPROVED", raising=False)
    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    dialog = TeamsTapShareDialog((_tap(),), service, _session())
    destination = TeamsDestination(
        kind=TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE,
        chat_id="19:peer@thread.v2",
        tenant_id=TENANT,
        operator_object_id=OPERATOR,
        label="1:1",
        verification_summary="verified",
        peer_object_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        peer_user_principal_name="peer@contoso.com",
    )
    dialog._controller._destination = destination
    dialog._on_discovery_completed(
        TeamsDestinationDiscoveryResult(
            status=TeamsDestinationDiscoveryStatus.FOUND,
            diagnostic=TeamsDiscoveryDiagnostic.NONE,
            destination=destination,
            detail="verified",
            chats_examined=1,
        )
    )
    assert not dialog._send_button.isEnabled()
    dialog.close()
