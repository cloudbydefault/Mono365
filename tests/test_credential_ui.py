import os
from datetime import datetime
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import QApplication, QDialogButtonBox, QPushButton

from mono365.actions.definitions import ACTION_CREATE_TAP, ACTION_RESET_PASSWORD
from mono365.actions.ephemeral import EphemeralCredential, EphemeralCredentialKind
from mono365.actions.execution_bundle import ActionExecutionOutcome
from mono365.actions.plan import (
    ActionExecutionResult,
    ActionPlan,
    ActionPlanTarget,
    ActionStatus,
    ActionTargetResult,
    TargetEligibility,
    TargetOutcome,
    VerificationState,
)
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.actions.models import RiskLevel
from mono365.actions.definitions import capabilities_for_action
from mono365.core.deployment import DeploymentConfig
from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import (
    GraphConnection,
    GraphConnectionState,
    GraphSession,
    LiveUser,
    OperatorIdentity,
)
from mono365.ui.action_state import ActionFlowController
from mono365.ui.action_workflow import ActionConfirmDialog
from mono365.ui.credential_result import (
    CredentialCreatedDialog,
    copy_secret_to_clipboard,
    secret_digest,
    _schedule_clipboard_clear,
)
from mono365.ui.main_window import MainWindow
from mono365.ui.views.settings import SettingsView

SENTINEL = "SUPER_SECRET_MUST_NEVER_APPEAR"
TARGET = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
TENANT = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 9, 25, 12, 0)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _credential(kind=EphemeralCredentialKind.PASSWORD, **kwargs) -> EphemeralCredential:
    defaults = {
        "operation_id": "op-1",
        "target_object_id": TARGET,
        "target_upn": "user@example.test",
        "target_display_name": "User",
        "kind": kind,
        "secret_value": SENTINEL,
    }
    defaults.update(kwargs)
    return EphemeralCredential(**defaults)


def test_credential_dialog_warning_and_rows(qapp) -> None:
    dialog = CredentialCreatedDialog(
        (
            _credential(),
            _credential(
                kind=EphemeralCredentialKind.TEMPORARY_ACCESS_PASS,
                lifetime_minutes=60,
                is_usable_once=True,
                starts_at=NOW,
            ),
        )
    )
    assert "shown once" in dialog._warning.text().casefold()
    assert dialog.credential_text_at(0) == SENTINEL
    details = dialog._table.item(1, 4).text()
    assert "Lifetime: 60 min" in details
    assert "One-time: Yes" in details
    copy_buttons = [
        button
        for button in dialog.findChildren(QPushButton)
        if button.text() == "Copy"
    ]
    assert len(copy_buttons) == 2
    copy_all = dialog.copy_all_button()
    assert copy_all is not None
    assert copy_all.text() == "Copy all credentials"


def test_credential_dialog_close_discards_plaintext(qapp) -> None:
    dialog = CredentialCreatedDialog((_credential(),))
    assert SENTINEL in dialog.credential_text_at(0)
    dialog.accept()
    assert dialog.credential_text_at(0) == ""
    assert SENTINEL not in dialog.credential_text_at(0)


def test_credential_dialog_discard_clears_copy_callbacks(qapp) -> None:
    from mono365.ui.credential_result import callable_retains_string

    clipboard = QGuiApplication.clipboard()
    assert clipboard is not None
    dialog = CredentialCreatedDialog((_credential(),))
    handlers_before = dialog.copy_handlers()
    assert handlers_before
    for handler in handlers_before:
        assert not callable_retains_string(handler, SENTINEL)
    copy_button = dialog.copy_button_at(0)
    assert copy_button is not None
    copy_button.click()
    assert clipboard.text() == SENTINEL
    clipboard.clear()
    dialog.accept()
    assert dialog.credential_text_at(0) == ""
    assert dialog.copy_handlers() == ()
    copy_button = dialog.copy_button_at(0)
    assert copy_button is not None
    copy_button.click()
    assert clipboard.text() == ""


def test_clipboard_copy_and_clear_when_unchanged(qapp) -> None:
    from mono365.ui.credential_result import _clear_clipboard_if_digest_matches

    clipboard = QGuiApplication.clipboard()
    assert clipboard is not None
    copy_secret_to_clipboard(SENTINEL, schedule_clear=lambda _secret: None)
    assert clipboard.text() == SENTINEL
    _clear_clipboard_if_digest_matches(secret_digest(SENTINEL))
    assert clipboard.text() == ""


def test_clipboard_clear_skips_when_changed(qapp) -> None:
    clipboard = QGuiApplication.clipboard()
    assert clipboard is not None
    clipboard.setText(SENTINEL)
    from mono365.ui.credential_result import _clear_clipboard_if_digest_matches

    clipboard.setText("something else")
    _clear_clipboard_if_digest_matches(secret_digest(SENTINEL))
    assert clipboard.text() == "something else"


def test_clipboard_timer_closure_does_not_retain_plaintext(qapp, monkeypatch) -> None:
    callbacks: list = []

    def capture(_ms, callback) -> None:
        callbacks.append(callback)

    monkeypatch.setattr(QTimer, "singleShot", capture)
    _schedule_clipboard_clear(SENTINEL)
    assert callbacks
    closure_repr = repr(callbacks[0].__closure__)
    assert SENTINEL not in closure_repr


def test_reset_confirmation_requires_reset(qapp) -> None:
    plan = _plan(ACTION_RESET_PASSWORD, "Reset password")
    dialog = ActionConfirmDialog(plan)
    execute = dialog.findChild(QDialogButtonBox).button(
        QDialogButtonBox.StandardButton.Yes
    )
    assert execute is not None
    assert not execute.isEnabled()
    dialog._typed.setText("RESET")
    assert execute.isEnabled()


def test_tap_confirmation_requires_tap(qapp) -> None:
    plan = _plan(ACTION_CREATE_TAP, "Temporary Access Pass")
    dialog = ActionConfirmDialog(plan)
    execute = dialog.findChild(QDialogButtonBox).button(
        QDialogButtonBox.StandardButton.Yes
    )
    dialog._typed.setText("TAP")
    assert execute.isEnabled()


def test_settings_shows_reset_and_tap_permission_indicators(qapp, tmp_path) -> None:
    paths = AppPaths(tmp_path)
    paths.ensure_directories()
    settings = SettingsStore(paths.settings_file).load()
    view = SettingsView(paths, settings)
    session = GraphSession(
        tenant_id=TENANT,
        account_name="Admin",
        username="admin@example.test",
        home_account_id="home",
        granted_capabilities=frozenset(
            {
                GraphCapability.USER_RESET_PASSWORD,
                GraphCapability.USER_TAP_READWRITE,
            }
        ),
        connected_at=NOW,
        operator=OperatorIdentity(
            object_id=OPERATOR,
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        auth_provider=AuthProvider.DEPLOYMENT,
    )
    connection = GraphConnection(
        state=GraphConnectionState.CONNECTED,
        session=session,
        auth_mode=session.auth_provider,
    )
    deployment = DeploymentConfig(
        TENANT,
        "22222222-2222-4222-8222-222222222222",
        organization_name="Example Corp",
    )
    view.update_graph_connection(connection, deployment)
    text = view.graph_status.text()
    assert "Reset passwords ✓" in text
    assert "Temporary Access Pass ✓" in text


def test_execution_done_populates_ephemeral_on_main_thread(qapp) -> None:
    service = MagicMock()
    service.generation = 1
    controller = ActionFlowController(service, MagicMock())
    credential = _credential()
    outcome = ActionExecutionOutcome(
        plan=_plan(ACTION_RESET_PASSWORD, "Reset password"),
        execution=ActionExecutionResult(
            operation_id="op-1",
            action_id=ACTION_RESET_PASSWORD,
            status=ActionStatus.SUCCEEDED,
            target_results=(),
            completed_at=NOW,
        ),
        ephemeral_credentials=(credential,),
    )
    controller._execution_done(MagicMock(), outcome)
    assert controller.ephemeral_credentials[0].secret_value == SENTINEL
    controller.clear_ephemeral_credentials()
    assert controller.ephemeral_credentials == ()


def test_identity_launcher_and_home(qapp, tmp_path) -> None:
    paths = AppPaths(tmp_path)
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    buttons = {
        button.text(): button
        for button in window._identities_view.findChildren(QPushButton)
    }
    assert buttons["Reset passwords"].isEnabled()
    assert buttons["Temporary Access Pass"].isEnabled()
    assert not buttons["Offboard users"].isEnabled()
    assert not buttons["Delete users"].isEnabled()


def _plan(action_id: str, label: str) -> ActionPlan:
    target = ActionTarget(
        target_type="user",
        object_id=TARGET,
        display_name="User",
        user_principal_name="user@example.test",
        origin=ActionTargetOrigin.MANUAL_LIVE,
        live_user=LiveUser(
            id=TARGET,
            display_name="User",
            user_principal_name="user@example.test",
            mail=None,
            account_enabled=True,
            user_type="Member",
        ),
    )
    return ActionPlan(
        operation_id="op-1",
        action_id=action_id,
        action_label=label,
        tenant_id=TENANT,
        operator=OperatorIdentity(
            object_id=OPERATOR,
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        created_at=NOW,
        targets=(
            ActionPlanTarget(
                target=target,
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="",
                current_state="",
                planned_change=label,
            ),
        ),
        risk_level=RiskLevel.SENSITIVE,
        status=ActionStatus.PREVIEW_READY,
        required_capabilities=capabilities_for_action(action_id),
        confirmed=False,
    )
