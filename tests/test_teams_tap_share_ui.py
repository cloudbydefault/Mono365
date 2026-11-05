"""Checkpoint B: Share TAPs via Teams UI and policy tests."""

from __future__ import annotations

import inspect
import logging
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton

from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, OperatorIdentity
from mono365.teams.tap_message import (
    confirmation_recipient_lines,
    format_datetime_for_display,
    format_tap_teams_message,
    shareable_tap_credentials,
)
from mono365.teams.tap_sharing import send_tap_share_message
from mono365.teams.tap_sharing_policy import (
    TeamsTapSharingPolicyError,
    evaluate_tap_sharing_authorization,
    real_tap_teams_transmission_allowed,
    require_real_tap_teams_transmission_allowed,
)
from mono365.teams.tap_cleanup_models import TapCleanupStatus
from mono365.teams.tap_validation import TapShareValidationError, validate_taps_for_teams_send
from mono365.ui.credential_result import CredentialCreatedDialog
from mono365.ui.teams_tap_share_dialog import TeamsTapShareDialog
from mono365.ui.teams_tap_share_state import (
    TapShareDiscoveryContext,
    TapShareSendState,
    TeamsTapShareController,
)

SYNTHETIC_SECRET = "SYNTH-AAAA-BBBB-CCCC"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TENANT = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)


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
        "expires_at": NOW + timedelta(hours=2),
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
    monkeypatch.delenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", raising=False)
    session = _session()
    assert not real_tap_teams_transmission_allowed(session)
    with pytest.raises(TeamsTapSharingPolicyError):
        require_real_tap_teams_transmission_allowed(session)


def test_tenant_binding_required_when_opt_in_set(monkeypatch) -> None:
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_APPROVED", "1")
    monkeypatch.delenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", raising=False)
    status = evaluate_tap_sharing_authorization(_session())
    assert not status.authorized_for_real_send
    assert "tenant binding" in status.summary.casefold()


def test_tenant_binding_must_match_session(monkeypatch) -> None:
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_APPROVED", "1")
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", "22222222-2222-4222-8222-222222222222")
    status = evaluate_tap_sharing_authorization(_session())
    assert not status.authorized_for_real_send


def test_send_tap_share_message_has_no_caller_policy_bypass() -> None:
    params = inspect.signature(send_tap_share_message).parameters
    assert "transmission_allowed" not in params


def test_upn_change_invalidates_tap_share_destination(qapp) -> None:
    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    dialog = TeamsTapShareDialog((_tap(),), service, _session())
    dialog._controller._destination = MagicMock()
    dialog._controller._set_send_state(TapShareSendState.READY)
    dialog._coworker_upn.setText("peer@contoso.com")
    dialog._coworker_upn.setText("other@contoso.com")
    assert dialog._controller.verified_destination is None
    assert not dialog._send_button.isEnabled()
    dialog.close()


def test_duplicate_send_blocked_while_sending(qapp) -> None:
    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    controller = TeamsTapShareController(service, (_tap(),))
    controller._destination = MagicMock()
    controller._set_send_state(TapShareSendState.SENDING)
    with pytest.raises(ValueError, match="already in progress"):
        controller.send_taps()


def test_send_blocked_after_sent(qapp) -> None:
    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    controller = TeamsTapShareController(service, (_tap(),))
    controller._destination = MagicMock()
    controller._set_send_state(TapShareSendState.SENT)
    with pytest.raises(ValueError, match="already sent"):
        controller.send_taps()


def test_send_blocked_after_ui_closed(qapp) -> None:
    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    controller = TeamsTapShareController(service, (_tap(),))
    controller._destination = MagicMock()
    controller._set_send_state(TapShareSendState.READY)
    controller.mark_ui_closed()
    with pytest.raises(ValueError, match="no longer active"):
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
    dialog._controller._set_send_state(TapShareSendState.READY)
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


def test_expired_tap_rejected_before_send(qapp) -> None:
    expired = _tap(expires_at=NOW - timedelta(minutes=1))
    with pytest.raises(TapShareValidationError, match="expired"):
        validate_taps_for_teams_send((expired,), now=NOW)


def test_naive_datetime_display_not_labeled_utc(qapp) -> None:
    naive = datetime(2026, 10, 30, 15, 30)
    text = format_datetime_for_display(naive)
    assert "UTC" not in text
    assert "timezone not specified" in text


def test_confirmation_lists_every_recipient(qapp) -> None:
    lines = confirmation_recipient_lines(
        (
            _tap(target_upn="one@contoso.com"),
            _tap(target_upn="two@contoso.com", target_display_name="Two"),
        ),
        reveal_exact_taps=False,
    )
    assert len(lines) == 2
    assert "one@contoso.com" in lines[0]
    assert "two@contoso.com" in lines[1]


def test_remove_after_expiry_checkbox_defaults_off(qapp) -> None:
    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    dialog = TeamsTapShareDialog((_tap(),), service, _session())
    assert not dialog._remove_after_expiry.isChecked()


def test_cleanup_status_section_displays_scheduled_record(qapp, tmp_path) -> None:
    from mono365.teams.tap_cleanup_models import TapCleanupStatus, TapMessageCleanupRecord
    from mono365.teams.tap_cleanup_store import TapMessageCleanupStore
    from uuid import uuid4

    store = TapMessageCleanupStore(tmp_path / "cleanup.json")
    due = NOW + timedelta(hours=2)
    record = TapMessageCleanupRecord(
        record_id=str(uuid4()),
        tenant_id=TENANT,
        sender_object_id=OPERATOR,
        chat_id="19:peer@thread.v2",
        message_id="1700000000000",
        cleanup_due_at=due,
        status=TapCleanupStatus.PENDING_AUTHORIZATION,
        attempt_count=2,
    )
    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    dialog = TeamsTapShareDialog((_tap(),), service, _session(), cleanup_store=store)
    dialog._cleanup_record = record
    dialog._refresh_cleanup_ui()
    assert dialog._cleanup_status.text().startswith("Cleanup pending authorization ·")
    assert "Attempts: 2" in dialog._cleanup_details.toPlainText()
    assert not dialog._cleanup_retry.isHidden()


def _cleanup_record_for_status(status) -> "TapMessageCleanupRecord":
    from mono365.teams.tap_cleanup_models import TapMessageCleanupRecord
    from uuid import uuid4

    due = datetime(2026, 10, 31, 14, 51, tzinfo=timezone.utc)
    return TapMessageCleanupRecord(
        record_id=str(uuid4()),
        tenant_id=TENANT,
        sender_object_id=OPERATOR,
        chat_id="19:peer@thread.v2",
        message_id="1700000000000",
        cleanup_due_at=due,
        status=status,
        attempt_count=1,
    )


@pytest.mark.parametrize(
    "status",
    list(TapCleanupStatus),
    ids=lambda status: status.name.lower(),
)
def test_format_cleanup_compact_for_every_status(status, qapp) -> None:
    due = datetime(2026, 10, 31, 14, 51, tzinfo=timezone.utc)
    stamp = due.astimezone().strftime("%d %b %H:%M %Z")
    expected_by_status = {
        TapCleanupStatus.SCHEDULED: f"Cleanup scheduled · {stamp}",
        TapCleanupStatus.DUE: f"Cleanup due · {stamp}",
        TapCleanupStatus.IN_PROGRESS: f"Cleanup in progress · {stamp}",
        TapCleanupStatus.COMPLETED: "Cleanup completed · soft-delete accepted",
        TapCleanupStatus.PENDING_AUTHORIZATION: (
            f"Cleanup pending authorization · {stamp}"
        ),
        TapCleanupStatus.FAILED: f"Cleanup failed · {stamp}",
        TapCleanupStatus.UNCERTAIN: f"Cleanup uncertain · {stamp}",
    }
    record = _cleanup_record_for_status(status)
    assert TeamsTapShareDialog._format_cleanup_compact(record) == expected_by_status[status]


def test_cleanup_compact_label_refreshes_when_cleanup_completes(qapp) -> None:
    from mono365.teams.tap_cleanup_models import TapCleanupStatus, TapMessageCleanupRecord

    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    dialog = TeamsTapShareDialog((_tap(),), service, _session())
    scheduled = _cleanup_record_for_status(TapCleanupStatus.SCHEDULED)
    dialog._cleanup_record = scheduled
    dialog._refresh_cleanup_ui()
    assert dialog._cleanup_status.text().startswith("Cleanup scheduled ·")

    completed = TapMessageCleanupRecord(
        record_id=scheduled.record_id,
        tenant_id=scheduled.tenant_id,
        sender_object_id=scheduled.sender_object_id,
        chat_id=scheduled.chat_id,
        message_id=scheduled.message_id,
        cleanup_due_at=scheduled.cleanup_due_at,
        status=TapCleanupStatus.COMPLETED,
        attempt_count=scheduled.attempt_count + 1,
    )
    dialog._on_cleanup_completed(completed)
    assert (
        dialog._cleanup_status.text() == "Cleanup completed · soft-delete accepted"
    )


def test_successful_send_scrubs_preview_and_disables_send(qapp, monkeypatch) -> None:
    from mono365.teams.destination import TeamsDestination, TeamsDestinationKind
    from mono365.teams.messaging import TeamsGraphMessageResult
    from mono365.teams.tap_sharing import TeamsTapShareSendResult

    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_APPROVED", "1")
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", TENANT)
    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    dialog = TeamsTapShareDialog((_tap(),), service, _session())
    dialog._show_exact = True
    dialog._refresh_preview_table()
    secret_item = dialog._preview.item(0, 2)
    assert secret_item is not None
    assert SYNTHETIC_SECRET in secret_item.text()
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
    result = TeamsTapShareSendResult(
        destination=destination,
        graph_result=TeamsGraphMessageResult(
            http_status=201,
            message_id="msg-1",
            request_id="req-1",
        ),
        delivery_note="accepted",
        tap_count=1,
    )
    dialog._controller._set_send_state(TapShareSendState.SENT)
    dialog._on_send_completed(result)
    assert not dialog._send_button.isEnabled()
    assert SYNTHETIC_SECRET not in secret_item.text()
    assert dialog._tap_credentials == ()
    assert dialog._controller._credentials == ()
    assert dialog._preview_section.isHidden()
    assert not dialog._success_receipt.isHidden()
    assert "Message accepted · HTTP 201 · 1 TAP" in dialog._success_receipt.text()
    assert "peer@contoso.com" in dialog._success_receipt.text()
    dialog.close()


def test_delivery_uncertain_does_not_enable_resend(qapp) -> None:
    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    dialog = TeamsTapShareDialog((_tap(),), service, _session())
    dialog._controller._destination = MagicMock()
    dialog._controller._set_send_state(TapShareSendState.READY)
    dialog._controller._set_send_state(TapShareSendState.DELIVERY_UNCERTAIN)
    dialog._on_operation_failed(
        "Delivery uncertain. Inspect the Teams conversation before attempting anything else."
    )
    assert not dialog._send_button.isEnabled()
    dialog.close()


def test_reject_blocked_while_sending(qapp, monkeypatch) -> None:
    monkeypatch.setattr(
        "mono365.ui.teams_tap_share_dialog.QMessageBox.warning",
        lambda *args, **kwargs: None,
    )
    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    dialog = TeamsTapShareDialog((_tap(),), service, _session())
    dialog._controller._set_send_state(TapShareSendState.SENDING)
    dialog.reject()
    assert dialog._controller.ui_open
    dialog.close()


def test_send_done_session_change_is_delivery_uncertain(qapp) -> None:
    service = MagicMock()
    service.generation = 2
    service.session = _session()
    service._auth = MagicMock()
    controller = TeamsTapShareController(service, (_tap(),))
    controller._set_send_state(TapShareSendState.SENDING)
    worker = MagicMock()
    controller._send_done(worker, MagicMock(), generation=1)
    assert controller.send_state is TapShareSendState.DELIVERY_UNCERTAIN


def test_send_failed_session_change_is_delivery_uncertain(qapp) -> None:
    service = MagicMock()
    service.generation = 2
    service.session = _session()
    service._auth = MagicMock()
    controller = TeamsTapShareController(service, (_tap(),))
    controller._set_send_state(TapShareSendState.SENDING)
    worker = MagicMock()
    controller._send_failed(worker, "Graph error", generation=1)
    assert controller.send_state is TapShareSendState.DELIVERY_UNCERTAIN


def test_stale_discovery_completion_does_not_emit(qapp) -> None:
    from mono365.teams.discovery import (
        TeamsDestinationDiscoveryResult,
        TeamsDestinationDiscoveryStatus,
        TeamsDiscoveryDiagnostic,
    )
    from mono365.ui.teams_integration_state import (
        TeamsDiscoveryMode,
        TeamsDiscoveryRequestContext,
        _DiscoveryWorkerResult,
    )

    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    controller = TeamsTapShareController(service, (_tap(),))
    controller.begin_discovery(coworker_upn="new@contoso.com")
    active = controller._active_discovery_context
    assert active is not None
    stale_context = TapShareDiscoveryContext(token=active.token - 1, coworker_upn="old@contoso.com")
    stale_teams_context = TeamsDiscoveryRequestContext(
        token=stale_context.token,
        mode=TeamsDiscoveryMode.TEST_USER_ONE_TO_ONE,
        test_user_upn="old@contoso.com",
    )
    stale_result = _DiscoveryWorkerResult(
        context=stale_teams_context,
        discovery=TeamsDestinationDiscoveryResult(
            status=TeamsDestinationDiscoveryStatus.NOT_FOUND,
            diagnostic=TeamsDiscoveryDiagnostic.NONE,
            destination=None,
            detail="stale failure",
            chats_examined=0,
        ),
    )
    received: list[object] = []
    controller.discovery_completed.connect(received.append)
    controller._destination = MagicMock()
    controller._discovery_done(MagicMock(), stale_result, generation=1)
    assert received == []
    assert controller.verified_destination is not None


def test_share_dialog_compact_intro_and_no_synthetic_test(qapp) -> None:
    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    dialog = TeamsTapShareDialog((_tap(),), service, _session())
    assert not any(
        button.text().startswith("Send synthetic Adaptive Card test")
        for button in dialog.findChildren(QPushButton)
    )
    labels = [label.text() for label in dialog.findChildren(QLabel)]
    assert any(
        text.startswith("Send Temporary Access Passes to a verified coworker")
        for text in labels
    )
    assert dialog._scroll is not None
    dialog.close()


def test_share_dialog_shows_auth_failure_and_policy_details(qapp, monkeypatch) -> None:
    monkeypatch.delenv("MONO365_TEAMS_TAP_SHARING_APPROVED", raising=False)
    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    dialog = TeamsTapShareDialog((_tap(),), service, _session())
    assert dialog._auth_readiness.isHidden()
    assert not dialog._auth_failure.isHidden()
    assert "Settings" in dialog._auth_failure.text()
    assert not dialog._policy_details_toggle.isHidden()
    dialog._policy_details_toggle.setChecked(True)
    assert "Settings" in dialog._policy_details.toPlainText()
    dialog.close()


def test_share_dialog_readiness_when_authorized(qapp, monkeypatch, tmp_path) -> None:
    from mono365.teams.tap_sharing_authorization_store import TapSharingAuthorizationStore

    store = TapSharingAuthorizationStore(tmp_path / "auth.json")
    store.set_enabled(
        tenant_id=TENANT,
        operator_object_id=OPERATOR,
        enabled=True,
        updated_at=NOW,
    )
    monkeypatch.setattr(
        "mono365.teams.tap_sharing_policy.default_tap_sharing_authorization_store",
        lambda: store,
    )
    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    dialog = TeamsTapShareDialog((_tap(),), service, _session())
    assert not dialog._auth_readiness.isHidden()
    assert "Teams TAP sharing enabled for this tenant" in dialog._auth_readiness.text()
    assert "does not replace organizational approval" in dialog._auth_readiness.text()
    assert dialog._policy_details_toggle.isHidden()
    dialog.close()


def test_share_dialog_readiness_when_authorized_legacy_env(qapp, monkeypatch) -> None:
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_APPROVED", "1")
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", TENANT)
    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    dialog = TeamsTapShareDialog((_tap(),), service, _session())
    assert not dialog._auth_readiness.isHidden()
    assert "Teams TAP sharing enabled for this tenant" in dialog._auth_readiness.text()
    assert dialog._policy_details_toggle.isHidden()
    dialog.close()


def test_failed_send_keeps_credential_preview_visible(qapp) -> None:
    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    dialog = TeamsTapShareDialog((_tap(),), service, _session())
    dialog._controller._destination = MagicMock()
    dialog._controller._set_send_state(TapShareSendState.FAILED)
    dialog._on_operation_failed("Graph rejected the send.")
    assert not dialog._preview_section.isHidden()
    dialog.close()


def test_stale_discovery_error_does_not_emit(qapp) -> None:
    service = MagicMock()
    service.generation = 1
    service.session = _session()
    service._auth = MagicMock()
    controller = TeamsTapShareController(service, (_tap(),))
    controller.begin_discovery(coworker_upn="new@contoso.com")
    active = controller._active_discovery_context
    assert active is not None
    messages: list[str] = []
    controller.operation_failed.connect(messages.append)
    controller._discovery_failed(
        MagicMock(),
        "stale discovery error",
        generation=1,
        expected_token=active.token - 1,
    )
    assert messages == []
