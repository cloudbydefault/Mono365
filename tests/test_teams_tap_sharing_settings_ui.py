"""Settings UI for persistent Teams TAP sharing authorization."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.core.deployment import DeploymentConfig
from mono365.graph.auth_mode import AuthProvider, GraphAuthMode
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphConnection, GraphConnectionState, GraphSession, OperatorIdentity
from mono365.teams.tap_sharing_authorization_store import TapSharingAuthorizationStore
from mono365.ui.teams_tap_sharing_enable_confirm_dialog import TeamsTapSharingEnableConfirmDialog
from mono365.ui.teams_tap_sharing_settings_panel import TeamsTapSharingSettingsPanel

TENANT = "11111111-1111-4111-8111-111111111111"
OPERATOR = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
NOW = datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def auth_store(tmp_path):
    return TapSharingAuthorizationStore(tmp_path / "teams_tap_sharing_authorization.json")


def _deployment() -> DeploymentConfig:
    return DeploymentConfig(
        tenant_id=TENANT,
        client_id="cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        organization_name="Contoso Ltd",
    )


def _connection() -> GraphConnection:
    session = GraphSession(
        TENANT,
        "Operator",
        "operator@contoso.com",
        "home",
        frozenset({GraphCapability.SIGN_IN}),
        NOW,
        OperatorIdentity(
            object_id=OPERATOR,
            display_name="Operator",
            user_principal_name="operator@contoso.com",
            mail=None,
        ),
        AuthProvider.DEPLOYMENT,
    )
    return GraphConnection(
        state=GraphConnectionState.CONNECTED,
        configured_tenant_id=TENANT,
        session=session,
        auth_mode=GraphAuthMode.DEPLOYMENT,
    )


def test_settings_panel_default_disabled(qapp, auth_store) -> None:
    panel = TeamsTapSharingSettingsPanel(auth_store)
    panel.set_graph_connection(_connection(), _deployment())
    status = panel.findChild(type(panel._status_label), "TeamsTapSharingStatus")
    assert status is not None
    assert status.text() == "Status: Disabled"
    assert not panel._toggle.isChecked()


def test_settings_enable_requires_confirmation(qapp, auth_store) -> None:
    panel = TeamsTapSharingSettingsPanel(auth_store)
    panel.set_graph_connection(_connection(), _deployment())
    with patch.object(
        TeamsTapSharingEnableConfirmDialog,
        "confirm",
        return_value=False,
    ):
        panel._toggle.setChecked(True)
    assert not panel._toggle.isChecked()
    record = auth_store.get_record(tenant_id=TENANT, operator_object_id=OPERATOR)
    assert record is None


def test_settings_enable_persists_when_confirmed(qapp, auth_store) -> None:
    panel = TeamsTapSharingSettingsPanel(auth_store)
    panel.set_graph_connection(_connection(), _deployment())
    with patch.object(
        TeamsTapSharingEnableConfirmDialog,
        "confirm",
        return_value=True,
    ):
        panel._toggle.setChecked(True)
    assert panel._toggle.isChecked()
    assert panel._status_label.text() == "Status: Enabled"
    record = auth_store.get_record(tenant_id=TENANT, operator_object_id=OPERATOR)
    assert record is not None
    assert record.enabled


def test_settings_disable_persists(qapp, auth_store) -> None:
    auth_store.set_enabled(
        tenant_id=TENANT,
        operator_object_id=OPERATOR,
        enabled=True,
        updated_at=NOW,
    )
    panel = TeamsTapSharingSettingsPanel(auth_store)
    panel.set_graph_connection(_connection(), _deployment())
    panel._toggle.setChecked(False)
    record = auth_store.get_record(tenant_id=TENANT, operator_object_id=OPERATOR)
    assert record is not None
    assert not record.enabled


def test_settings_shows_legacy_environment_status(
    qapp,
    auth_store,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mono365.ui.teams_tap_sharing_settings_panel import (
        TeamsTapSharingSettingsPanel,
        _LEGACY_STATUS,
    )

    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_APPROVED", "1")
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", TENANT)
    panel = TeamsTapSharingSettingsPanel(auth_store)
    panel.set_graph_connection(_connection(), _deployment())
    assert panel._status_label.text() == _LEGACY_STATUS
    assert not panel._toggle.isChecked()


def test_settings_legacy_revoke_without_enabling_first(
    qapp,
    auth_store,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mono365.teams.tap_sharing_policy import evaluate_tap_sharing_authorization
    from mono365.ui.teams_tap_sharing_settings_panel import _LEGACY_STATUS

    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_APPROVED", "1")
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", TENANT)
    panel = TeamsTapSharingSettingsPanel(auth_store)
    panel.set_graph_connection(_connection(), _deployment())
    assert panel._status_label.text() == _LEGACY_STATUS
    assert not panel._legacy_revoke_button.isHidden()

    panel._revoke_legacy_authorization()

    assert panel._status_label.text() == "Status: Disabled"
    assert panel._legacy_revoke_button.isHidden()
    record = auth_store.get_record(tenant_id=TENANT, operator_object_id=OPERATOR)
    assert record is not None
    assert not record.enabled
    status = evaluate_tap_sharing_authorization(
        _connection().session,
        store=auth_store,
    )
    assert not status.authorized_for_real_send
    assert status.explicit_revocation


def test_settings_store_write_failure_restores_ui(
    qapp,
    auth_store,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mono365.teams.tap_sharing_authorization_store import TapSharingAuthorizationStoreError
    from mono365.ui.teams_tap_sharing_settings_panel import _LEGACY_STATUS

    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_APPROVED", "1")
    monkeypatch.setenv("MONO365_TEAMS_TAP_SHARING_TENANT_ID", TENANT)
    panel = TeamsTapSharingSettingsPanel(auth_store)
    panel.set_graph_connection(_connection(), _deployment())
    assert panel._status_label.text() == _LEGACY_STATUS

    with patch.object(
        auth_store,
        "set_enabled",
        side_effect=TapSharingAuthorizationStoreError("Could not save TAP sharing authorization"),
    ):
        panel._revoke_legacy_authorization()

    assert panel._status_label.text() == _LEGACY_STATUS
    assert "Could not save" in panel._feedback.text()
    assert auth_store.get_record(tenant_id=TENANT, operator_object_id=OPERATOR) is None
