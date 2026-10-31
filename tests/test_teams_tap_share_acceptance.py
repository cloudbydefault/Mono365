"""Synthetic acceptance harness for Checkpoint B Teams TAP sharing."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QThreadPool
from PyQt6.QtWidgets import QApplication, QPushButton

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import GraphErrorDetails, GraphRequestError
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.teams.destination import TeamsDestination, TeamsDestinationKind
from mono365.teams.discovery import (
    TeamsDestinationDiscoveryResult,
    TeamsDestinationDiscoveryStatus,
    TeamsDiscoveryDiagnostic,
)
from mono365.teams.messaging import TeamsGraphMessageResult
from mono365.teams.tap_message import confirmation_recipient_lines, format_tap_teams_message
from mono365.teams.tap_sharing import TeamsTapShareSendResult
from mono365.teams.tap_sharing_policy import TapSharingAuthorizationStatus
from mono365.ui import teams_tap_share_dialog as share_dialog_module
from mono365.ui.credential_result import CredentialCreatedDialog
from mono365.ui.teams_tap_share_confirm_dialog import TeamsTapShareConfirmDialog
from mono365.ui.teams_tap_share_dialog import TeamsTapShareDialog
from mono365.ui.teams_tap_share_state import TapShareSendState

OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
PEER = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
TENANT = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)
COWORKER_UPN = "coworker@contoso.com"
SYNTH_ALPHA = "SYNTH-TAP-ALPHA-0001"
SYNTH_BETA = "SYNTH-TAP-BETA-0002"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def sync_thread_pool(monkeypatch) -> None:
    def immediate_start(_pool, worker) -> None:
        worker.run()

    monkeypatch.setattr(QThreadPool, "start", immediate_start)


@pytest.fixture(autouse=True)
def deny_real_transmission_env(monkeypatch) -> None:
    monkeypatch.delenv("MONO365_TEAMS_TAP_SHARING_APPROVED", raising=False)
    monkeypatch.delenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", raising=False)


def _flush(qapp) -> None:
    for _ in range(8):
        qapp.processEvents()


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


def _service() -> MagicMock:
    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    return service


def _tap_bundle() -> tuple[EphemeralCredential, ...]:
    expires = datetime(2099, 6, 1, 12, 0, tzinfo=timezone.utc)
    return (
        EphemeralCredential(
            operation_id="op-alpha",
            target_object_id=PEER,
            target_upn="alpha@contoso.com",
            target_display_name="Alpha User",
            kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
            secret_value=SYNTH_ALPHA,
            expires_at=expires,
            is_usable_once=True,
        ),
        EphemeralCredential(
            operation_id="op-beta",
            target_object_id="cccccccc-cccc-4ccc-8ccc-cccccccccccc",
            target_upn="beta@contoso.com",
            target_display_name="Beta User",
            kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
            secret_value=SYNTH_BETA,
            expires_at=expires,
            is_usable_once=False,
        ),
    )


def _verified_destination() -> TeamsDestination:
    return TeamsDestination(
        kind=TeamsDestinationKind.VERIFIED_COWORKER_ONE_TO_ONE,
        chat_id="19:peer@thread.v2",
        tenant_id=TENANT,
        operator_object_id=OPERATOR,
        label="Verified coworker one-to-one chat",
        verification_summary="Synthetic verified destination",
        peer_object_id=PEER,
        peer_user_principal_name=COWORKER_UPN,
    )


def _discovery_found() -> TeamsDestinationDiscoveryResult:
    return TeamsDestinationDiscoveryResult(
        status=TeamsDestinationDiscoveryStatus.FOUND,
        diagnostic=TeamsDiscoveryDiagnostic.NONE,
        destination=_verified_destination(),
        detail="Synthetic 1:1 chat verified for acceptance testing.",
        chats_examined=1,
    )


def _authorized_status() -> TapSharingAuthorizationStatus:
    return TapSharingAuthorizationStatus(
        tenant_id=TENANT,
        local_operator_opt_in=True,
        tenant_binding_configured=True,
        tenant_binding_matches_session=True,
        authorized_for_real_send=True,
        summary="Synthetic test-only authorization (not organizational approval).",
    )


def _install_discovery_mock(monkeypatch) -> None:
    monkeypatch.setattr(
        "mono365.ui.teams_tap_share_state.discover_test_user_one_to_one_chat",
        lambda client, session, test_user_upn: (
            _discovery_found()
            if test_user_upn.casefold() == COWORKER_UPN.casefold()
            else TeamsDestinationDiscoveryResult(
                status=TeamsDestinationDiscoveryStatus.NOT_FOUND,
                diagnostic=TeamsDiscoveryDiagnostic.CONVERSATION_NOT_FOUND,
                destination=None,
                detail="not found",
                chats_examined=0,
            )
        ),
    )


def _install_graph_mocks(monkeypatch, *, send_impl) -> None:
    _install_discovery_mock(monkeypatch)
    monkeypatch.setattr(
        "mono365.ui.teams_tap_share_state.send_tap_share_message",
        send_impl,
    )
    monkeypatch.setattr(
        "mono365.teams.tap_sharing.require_real_tap_teams_transmission_allowed",
        lambda session: None,
    )
    monkeypatch.setattr(
        share_dialog_module,
        "evaluate_tap_sharing_authorization",
        lambda session: _authorized_status(),
    )
    monkeypatch.setattr(
        share_dialog_module.QMessageBox,
        "warning",
        lambda *args, **kwargs: None,
    )


def test_confirm_dialog_clears_exact_taps_after_dismissal(qapp) -> None:
    lines = confirmation_recipient_lines(
        _tap_bundle(),
        reveal_exact_taps=True,
    )
    dialog = TeamsTapShareConfirmDialog(
        destination_label="1:1 chat",
        participant_summary="Operator and coworker",
        recipient_lines=lines,
    )
    assert SYNTH_ALPHA in dialog._recipients.toPlainText()
    dialog.reject()
    assert dialog._recipients.toPlainText() == ""
    assert SYNTH_ALPHA not in dialog._recipients.toPlainText()

    dialog = TeamsTapShareConfirmDialog(
        destination_label="1:1 chat",
        participant_summary="Operator and coworker",
        recipient_lines=confirmation_recipient_lines(
            _tap_bundle(),
            reveal_exact_taps=True,
        ),
    )
    dialog.accept()
    assert dialog._recipients.toPlainText() == ""
    dialog.close()


def test_confirm_dialog_confirm_helper_scrubs_widget(qapp, monkeypatch) -> None:
    captured: list[TeamsTapShareConfirmDialog] = []
    original_init = TeamsTapShareConfirmDialog.__init__

    def tracking_init(self, *args, **kwargs) -> None:
        original_init(self, *args, **kwargs)
        captured.append(self)

    monkeypatch.setattr(TeamsTapShareConfirmDialog, "__init__", tracking_init)
    monkeypatch.setattr(
        TeamsTapShareConfirmDialog,
        "exec",
        lambda self: share_dialog_module.QDialog.DialogCode.Rejected,
    )
    assert not TeamsTapShareConfirmDialog.confirm(
        parent=None,
        destination_label="1:1",
        participant_summary="summary",
        credentials=_tap_bundle(),
        reveal_exact_taps=True,
    )
    assert len(captured) == 1
    assert captured[0]._recipients.toPlainText() == ""
    assert SYNTH_ALPHA not in captured[0]._recipients.toPlainText()


def test_checkpoint_b_synthetic_acceptance_flow(
    qapp,
    sync_thread_pool,
    monkeypatch,
) -> None:
    captured: dict[str, object] = {}

    def fake_send(client, destination, session, credentials, **kwargs):
        captured["content"] = format_tap_teams_message(credentials)
        return TeamsTapShareSendResult(
            destination=destination,
            graph_result=TeamsGraphMessageResult(
                http_status=201,
                message_id="synthetic-message-id",
                request_id="synthetic-request-id",
            ),
            delivery_note="Synthetic Graph acceptance (HTTP 201).",
            tap_count=len(credentials),
        )

    _install_discovery_mock(monkeypatch)
    monkeypatch.setattr(
        share_dialog_module.QMessageBox,
        "warning",
        lambda *args, **kwargs: None,
    )

    service = _service()
    taps = _tap_bundle()
    credential_dialog = CredentialCreatedDialog(
        taps,
        graph_session_service=service,
    )
    share_buttons = [
        button
        for button in credential_dialog.findChildren(QPushButton)
        if button.text() == "Share via Teams"
    ]
    assert len(share_buttons) == 1

    share_dialog = TeamsTapShareDialog(taps, service, _session(), parent=credential_dialog)
    share_dialog._coworker_upn.setText(COWORKER_UPN)

    assert SYNTH_ALPHA not in share_dialog._preview.item(0, 2).text()
    assert "alpha@contoso.com" in share_dialog._preview.item(0, 1).text()

    share_dialog._start_verify()
    _flush(qapp)
    assert share_dialog._controller.send_state is TapShareSendState.READY
    assert not share_dialog._send_button.isEnabled()

    monkeypatch.setattr(
        "mono365.ui.teams_tap_share_state.send_tap_share_message",
        fake_send,
    )
    monkeypatch.setattr(
        "mono365.teams.tap_sharing.require_real_tap_teams_transmission_allowed",
        lambda session: None,
    )
    monkeypatch.setattr(
        share_dialog_module,
        "evaluate_tap_sharing_authorization",
        lambda session: _authorized_status(),
    )

    confirm_calls: list[bool] = []

    def record_confirm(**kwargs) -> bool:
        lines = confirmation_recipient_lines(
            kwargs["credentials"],
            reveal_exact_taps=kwargs["reveal_exact_taps"],
        )
        assert len(lines) == 2
        confirm_calls.append(kwargs["reveal_exact_taps"])
        return True

    monkeypatch.setattr(
        TeamsTapShareConfirmDialog,
        "confirm",
        staticmethod(record_confirm),
    )

    share_dialog._show_exact_check.setChecked(True)
    _flush(qapp)
    share_dialog._sync_action_buttons()
    share_dialog._start_send()
    _flush(qapp)

    assert confirm_calls == [True]
    assert share_dialog._controller.send_state is TapShareSendState.SENT
    content = str(captured["content"])
    assert SYNTH_ALPHA in content and "alpha@contoso.com" in content
    assert SYNTH_BETA in content and "beta@contoso.com" in content
    assert content.index("alpha@contoso.com") < content.index(SYNTH_ALPHA)
    assert content.index("beta@contoso.com") < content.index(SYNTH_BETA)
    assert SYNTH_ALPHA not in share_dialog._preview.item(0, 2).text()
    assert share_dialog._tap_credentials == ()
    assert share_dialog._controller._credentials == ()
    with pytest.raises(ValueError, match="already sent"):
        share_dialog._controller.send_taps()

    credential_dialog.close()
    share_dialog.close()


def test_checkpoint_b_delivery_uncertain_on_timeout(
    qapp,
    sync_thread_pool,
    monkeypatch,
) -> None:
    def timeout_send(*_args, **_kwargs):
        raise GraphRequestError(
            GraphErrorDetails(
                status=0,
                code="delivery_uncertain",
                message=(
                    "Delivery uncertain. The Teams message may not have been sent. "
                    "Inspect the Teams conversation before attempting anything else."
                ),
                request_id=None,
                retries=0,
            )
        )

    _install_graph_mocks(monkeypatch, send_impl=timeout_send)
    monkeypatch.setattr(
        TeamsTapShareConfirmDialog,
        "confirm",
        staticmethod(lambda **kwargs: True),
    )

    share_dialog = TeamsTapShareDialog(_tap_bundle(), _service(), _session())
    share_dialog._coworker_upn.setText(COWORKER_UPN)
    share_dialog._start_verify()
    _flush(qapp)
    share_dialog._show_exact_check.setChecked(True)
    share_dialog._sync_action_buttons()
    share_dialog._start_send()
    _flush(qapp)

    assert share_dialog._controller.send_state is TapShareSendState.DELIVERY_UNCERTAIN
    assert not share_dialog._send_button.isEnabled()
    assert "Inspect the Teams conversation" in share_dialog._status.text()
    share_dialog.close()
