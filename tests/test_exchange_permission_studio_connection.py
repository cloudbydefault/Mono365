"""Exchange Permission Studio connection and discovery availability UX."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QPushButton

from mono365.actions.shared_mailbox_delegation import ExchangeDelegationResourceKind
from mono365.core.paths import AppPaths
from mono365.core.settings import SettingsStore
from mono365.exchange.models import (
    ExchangeConnectionInfo,
    ExchangeSessionStatus,
)
from mono365.graph.auth_mode import AuthProvider
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import (
    GraphConnection,
    GraphConnectionState,
    GraphSession,
    OperatorIdentity,
)
from mono365.ui.exchange_permission_studio import ExchangePermissionStudio
from mono365.ui.main_window import MainWindow
from tests.shared_mailbox_delegation_fakes import TENANT

NOW = datetime(2026, 10, 1, 12, 0)


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def _graph_session() -> GraphSession:
    return GraphSession(
        TENANT,
        "Admin",
        "admin@example.test",
        "home",
        frozenset({GraphCapability.USERS_READ}),
        NOW,
        OperatorIdentity(
            object_id="operator",
            display_name="Admin",
            user_principal_name="admin@example.test",
            mail=None,
        ),
        AuthProvider.POWERSHELL_TEST,
    )


def _connect_graph(window: MainWindow) -> None:
    session = _graph_session()
    window._graph_controller.service._test_session = session
    connection = GraphConnection(
        GraphConnectionState.CONNECTED,
        TENANT,
        session,
    )
    window._graph_controller.service.connection = connection
    window._update_graph_connection(connection)


def _studio_button(studio: ExchangePermissionStudio, text: str) -> QPushButton:
    for button in studio.findChildren(QPushButton):
        if button.text() == text:
            return button
    raise AssertionError(f"Button {text!r} not found")


def test_disconnected_smb_studio_shows_connect_and_disables_show_all(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.apply_exchange_connection_status(
        status_line="Exchange Online is not connected.",
        graph_signed_in=True,
    )
    studio.set_exchange_executable(False)
    studio.set_exchange_policy(
        connected=False,
        tenant_id=TENANT,
        exchange_epoch=1,
    )
    assert "not connected" in studio._exchange_connection_status.text()
    assert not studio._load_mailboxes_button.isEnabled()
    assert _studio_button(studio, "Connect Exchange Online").isEnabled()


def test_disconnected_dl_studio_disables_search_and_show_all(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.configure(ExchangeDelegationResourceKind.DISTRIBUTION_LIST)
    studio.apply_exchange_connection_status(
        status_line="Exchange Online is not connected.",
        graph_signed_in=True,
    )
    studio.set_exchange_executable(False)
    studio.set_exchange_policy(
        connected=False,
        tenant_id=TENANT,
        exchange_epoch=1,
    )
    assert not studio._group_search_box.isEnabled()
    assert not studio._group_show_all_button.isEnabled()


def test_open_clean_does_not_hide_disconnected_warning(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.apply_exchange_connection_status(
        status_line="Exchange Online is not connected.",
        graph_signed_in=True,
    )
    studio.set_exchange_executable(False)
    studio.set_exchange_policy(
        connected=False,
        tenant_id=TENANT,
        exchange_epoch=1,
    )
    studio.open_clean()
    assert "not connected" in studio._exchange_connection_status.text()
    assert _studio_button(studio, "Connect Exchange Online").isVisible()


def test_connected_policy_enables_smb_show_all(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.apply_exchange_connection_status(
        status_line="Exchange Online · Connected · admin@example.test",
        graph_signed_in=True,
    )
    studio.set_exchange_executable(True)
    studio.set_exchange_policy(
        connected=True,
        tenant_id=TENANT,
        exchange_epoch=1,
    )
    assert studio._load_mailboxes_button.isEnabled()
    assert "Connected" in studio._exchange_connection_status.text()
    assert not _studio_button(studio, "Connect Exchange Online").isVisible()


def test_connected_dl_enables_search_and_show_all(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.configure(ExchangeDelegationResourceKind.DISTRIBUTION_LIST)
    studio.apply_exchange_connection_status(
        status_line="Exchange Online · Connected",
        graph_signed_in=True,
    )
    studio.set_exchange_executable(True)
    studio.set_exchange_policy(
        connected=True,
        tenant_id=TENANT,
        exchange_epoch=1,
    )
    assert studio._group_search_box.isEnabled()
    assert studio._group_show_all_button.isEnabled()


def test_studio_connect_emits_exchange_connect_requested(qapp) -> None:
    studio = ExchangePermissionStudio()
    emitted: list[object] = []
    studio.exchange_connect_requested.connect(lambda: emitted.append(True))
    studio.apply_exchange_connection_status(
        status_line="Exchange Online is not connected.",
        graph_signed_in=True,
    )
    studio.set_exchange_executable(False)
    studio.set_exchange_policy(
        connected=False,
        tenant_id=TENANT,
        exchange_epoch=1,
    )
    _studio_button(studio, "Connect Exchange Online").click()
    assert len(emitted) == 1


def test_wrong_tenant_keeps_discovery_disabled(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.apply_exchange_connection_status(
        status_line=(
            "Exchange Online is not available for the current Microsoft Graph tenant."
        ),
        graph_signed_in=True,
    )
    studio.set_exchange_executable(False)
    studio.set_exchange_policy(
        connected=False,
        tenant_id=TENANT,
        exchange_epoch=1,
    )
    assert not studio._load_mailboxes_button.isEnabled()
    assert "not available" in studio._exchange_connection_status.text()


def test_connecting_disables_discovery_and_connect(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.set_exchange_executable(True)
    studio.set_exchange_policy(
        connected=True,
        tenant_id=TENANT,
        exchange_epoch=1,
    )
    studio.set_exchange_connecting(True)
    assert not studio._load_mailboxes_button.isEnabled()
    assert studio._exchange_connect_button.text() == "Connecting…"
    assert not studio._exchange_connect_button.isEnabled()


def test_back_to_exchange_works_while_disconnected(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.apply_exchange_connection_status(
        status_line="Exchange Online is not connected.",
        graph_signed_in=True,
    )
    studio.set_exchange_executable(False)
    studio.show()
    closed: list[int] = []
    studio.workflow_closed.connect(lambda: closed.append(1))
    _studio_button(studio, "← Back to Exchange").click()
    assert not studio.isVisible()
    assert closed == [1]


def test_main_window_connect_button_uses_existing_exchange_connect(
    tmp_path: Path, qapp, monkeypatch
) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    _connect_graph(window)
    monkeypatch.setattr(
        "mono365.actions.offboarding_exchange.exchange_cleanup_available",
        lambda *_a, **_k: False,
    )
    window._open_exchange_permission_studio()
    window._exchange_controller.connect_exchange = MagicMock()
    _studio_button(
        window._exchange_studio,
        "Connect Exchange Online",
    ).click()
    window._exchange_controller.connect_exchange.assert_called_once()
    window._exchange_studio.close()
    window.close()


def test_main_window_disconnected_open_then_connect_enables_show_all(
    tmp_path: Path, qapp, monkeypatch
) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    _connect_graph(window)

    def unavailable(*_args, **_kwargs) -> bool:
        return False

    monkeypatch.setattr(
        "mono365.actions.offboarding_exchange.exchange_cleanup_available",
        unavailable,
    )
    window._open_exchange_permission_studio()
    studio = window._exchange_studio
    assert studio.isVisible()
    assert not studio._load_mailboxes_button.isEnabled()
    assert "not connected" in studio._exchange_connection_status.text()

    def available(*_args, **_kwargs) -> bool:
        return True

    monkeypatch.setattr(
        "mono365.actions.offboarding_exchange.exchange_cleanup_available",
        available,
    )
    window._exchange_service.state.status = ExchangeSessionStatus.CONNECTED
    window._exchange_service.state.bound_graph_tenant_id = TENANT
    window._exchange_service.state.connection = ExchangeConnectionInfo(
        tenant_id=TENANT,
        user_principal_name="admin@example.test",
        connection_id="conn",
        state="Connected",
        token_expiry_utc=None,
        module_version="3.0.0",
    )
    window._sync_exchange_permission_binding(MagicMock())
    assert studio._load_mailboxes_button.isEnabled()
    assert "Connected" in studio._exchange_connection_status.text()
    studio.close()
    window.close()


def test_main_window_disconnected_dl_open_then_connect_enables_show_all(
    tmp_path: Path, qapp, monkeypatch
) -> None:
    paths = AppPaths(tmp_path / "app")
    paths.ensure_directories()
    window = MainWindow(paths, SettingsStore(paths.settings_file))
    _connect_graph(window)
    monkeypatch.setattr(
        "mono365.actions.offboarding_exchange.exchange_cleanup_available",
        lambda *_a, **_k: False,
    )
    window._open_distribution_list_permission_studio()
    studio = window._dl_membership_studio
    assert not studio._group_show_all_button.isEnabled()
    monkeypatch.setattr(
        "mono365.actions.offboarding_exchange.exchange_cleanup_available",
        lambda *_a, **_k: True,
    )
    window._exchange_service.state.status = ExchangeSessionStatus.CONNECTED
    window._exchange_service.state.bound_graph_tenant_id = TENANT
    window._exchange_service.state.connection = ExchangeConnectionInfo(
        tenant_id=TENANT,
        user_principal_name="admin@example.test",
        connection_id="conn",
        state="Connected",
        token_expiry_utc=None,
        module_version="3.0.0",
    )
    window._sync_exchange_permission_binding(MagicMock())
    assert studio._group_show_all_button.isEnabled()
    studio.close()
    window.close()


def test_graph_signed_out_shows_graph_message_and_disables_connect(qapp) -> None:
    studio = ExchangePermissionStudio()
    studio.apply_exchange_connection_status(
        status_line="Sign in to Microsoft Graph before connecting Exchange Online.",
        graph_signed_in=False,
    )
    studio.set_exchange_executable(False)
    assert not _studio_button(studio, "Connect Exchange Online").isEnabled()
