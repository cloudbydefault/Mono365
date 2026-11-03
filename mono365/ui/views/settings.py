from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from mono365.core.deployment import DeploymentConfig, organization_label
from mono365.core.paths import AppPaths
from mono365.core.settings import AppSettings, ReportSourceMode
from mono365.graph.auth_mode import GraphAuthMode
from mono365.graph.models import GraphConnection, GraphConnectionState
from mono365.ui.widgets import PageHeader


class SettingsView(QWidget):
    """Report-source preferences and Microsoft 365 operator sign-in."""

    save_requested = pyqtSignal(object)
    test_requested = pyqtSignal(object)
    graph_connect_requested = pyqtSignal()
    graph_sign_out_requested = pyqtSignal()
    deployment_setup_requested = pyqtSignal()
    teams_integration_test_requested = pyqtSignal()
    exchange_connect_requested = pyqtSignal()
    exchange_disconnect_requested = pyqtSignal()

    def __init__(
        self,
        paths: AppPaths,
        settings: AppSettings,
        *,
        teams_cleanup_panel: QWidget | None = None,
        teams_tap_sharing_panel: QWidget | None = None,
    ) -> None:
        super().__init__()
        self.setObjectName("SettingsPage")
        self._paths = paths
        self._deployment: DeploymentConfig | None = None

        self._scroll_area = QScrollArea()
        self._scroll_area.setObjectName("SettingsScrollArea")
        self._scroll_area.setWidgetResizable(True)
        self._scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll_area.setAutoFillBackground(True)

        content = QWidget()
        content.setObjectName("PageScrollContent")
        content.setAutoFillBackground(True)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.setSpacing(12)

        heading = PageHeader(
            "Settings",
            "Choose where Mono365 discovers current report snapshots. "
            "Discovery is read-only and does not load CSV rows.",
        )

        panel = QFrame()
        panel.setObjectName("Panel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(18, 16, 18, 18)
        panel_layout.setSpacing(10)

        panel_title = QLabel("REPORT SOURCE")
        panel_title.setObjectName("PanelTitle")
        panel_layout.addWidget(panel_title)

        self.local_radio = QRadioButton("Mono365 local report folder")
        self.external_radio = QRadioButton("External/shared report folder")
        panel_layout.addWidget(self.local_radio)

        local_path = QLabel(str(paths.reports))
        local_path.setObjectName("Muted")
        local_path.setWordWrap(True)
        panel_layout.addWidget(local_path)
        panel_layout.addSpacing(6)
        panel_layout.addWidget(self.external_radio)

        path_row = QHBoxLayout()
        self.external_path = QLineEdit()
        self.external_path.setPlaceholderText("Choose an existing folder")
        self.browse_button = QPushButton("Browse…")
        path_row.addWidget(self.external_path, 1)
        path_row.addWidget(self.browse_button)
        panel_layout.addLayout(path_row)

        self.feedback = QLabel()
        self.feedback.setObjectName("Muted")
        self.feedback.setWordWrap(True)
        panel_layout.addWidget(self.feedback)

        actions = QHBoxLayout()
        actions.addStretch()
        self.test_button = QPushButton("Test / Refresh")
        self.save_button = QPushButton("Save")
        actions.addWidget(self.test_button)
        actions.addWidget(self.save_button)
        panel_layout.addLayout(actions)

        graph_panel = QFrame()
        graph_panel.setObjectName("Panel")
        graph_layout = QVBoxLayout(graph_panel)
        graph_layout.setContentsMargins(18, 16, 18, 18)
        graph_layout.setSpacing(8)
        graph_title = QLabel("MICROSOFT 365")
        graph_title.setObjectName("PanelTitle")
        graph_layout.addWidget(graph_title)
        self.graph_status = QLabel("PowerShell test sign-in available")
        self.graph_status.setObjectName("Muted")
        self.graph_status.setWordWrap(True)
        graph_layout.addWidget(self.graph_status)
        self.graph_auth_note = QLabel()
        self.graph_auth_note.setObjectName("Muted")
        self.graph_auth_note.setWordWrap(True)
        self.graph_auth_note.hide()
        graph_layout.addWidget(self.graph_auth_note)
        graph_actions = QHBoxLayout()
        graph_actions.addStretch()
        self.graph_connect_button = QPushButton("Sign in with Microsoft")
        self.graph_sign_out_button = QPushButton("Sign out")
        self.deployment_setup_button = QPushButton("Advanced deployment setup…")
        self.teams_integration_test_button = QPushButton("Teams integration test…")
        graph_actions.addWidget(self.deployment_setup_button)
        graph_actions.addWidget(self.teams_integration_test_button)
        graph_actions.addWidget(self.graph_connect_button)
        graph_actions.addWidget(self.graph_sign_out_button)
        graph_layout.addLayout(graph_actions)

        self._teams_cleanup_panel = teams_cleanup_panel
        self._teams_tap_sharing_panel = teams_tap_sharing_panel

        exchange_panel = QFrame()
        exchange_panel.setObjectName("Panel")
        exchange_layout = QVBoxLayout(exchange_panel)
        exchange_layout.setContentsMargins(18, 16, 18, 18)
        exchange_layout.setSpacing(8)
        exchange_title = QLabel("EXCHANGE ONLINE")
        exchange_title.setObjectName("PanelTitle")
        exchange_layout.addWidget(exchange_title)
        self.exchange_status = QLabel("Exchange Online is disconnected.")
        self.exchange_status.setObjectName("Muted")
        self.exchange_status.setWordWrap(True)
        exchange_layout.addWidget(self.exchange_status)
        exchange_actions = QHBoxLayout()
        exchange_actions.addStretch()
        self.exchange_connect_button = QPushButton("Connect Exchange Online")
        self.exchange_disconnect_button = QPushButton("Disconnect")
        exchange_actions.addWidget(self.exchange_connect_button)
        exchange_actions.addWidget(self.exchange_disconnect_button)
        exchange_layout.addLayout(exchange_actions)

        self.save_button.setObjectName("PrimaryAction")
        self.graph_connect_button.setObjectName("PrimaryAction")
        self.exchange_connect_button.setObjectName("PrimaryAction")

        layout.addWidget(heading)
        layout.addSpacing(6)
        layout.addWidget(panel)
        layout.addWidget(graph_panel)
        if self._teams_tap_sharing_panel is not None:
            layout.addWidget(self._teams_tap_sharing_panel)
        if self._teams_cleanup_panel is not None:
            layout.addWidget(self._teams_cleanup_panel)
        layout.addWidget(exchange_panel)
        layout.addStretch()

        self._scroll_area.setWidget(content)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._scroll_area)

        self.local_radio.toggled.connect(self._update_enabled_state)
        self.external_radio.toggled.connect(self._update_enabled_state)
        self.browse_button.clicked.connect(self._browse)
        self.test_button.clicked.connect(self._test)
        self.save_button.clicked.connect(self._save)
        self.graph_connect_button.clicked.connect(self.graph_connect_requested.emit)
        self.graph_sign_out_button.clicked.connect(self.graph_sign_out_requested.emit)
        self.deployment_setup_button.clicked.connect(self.deployment_setup_requested.emit)
        self.teams_integration_test_button.clicked.connect(
            self.teams_integration_test_requested.emit
        )
        self.exchange_connect_button.clicked.connect(self.exchange_connect_requested.emit)
        self.exchange_disconnect_button.clicked.connect(
            self.exchange_disconnect_requested.emit
        )
        self._candidate_testing = False
        self.set_settings(settings)
        self.set_deployment(None)

    def set_settings(self, settings: AppSettings) -> None:
        self.set_report_source(settings)

    def set_deployment(self, deployment: DeploymentConfig | None) -> None:
        self._deployment = deployment
        self._refresh_graph_panel_text()

    def set_report_source(self, settings: AppSettings) -> None:
        self._confirm_destructive_actions = settings.confirm_destructive_actions
        self.local_radio.setChecked(
            settings.report_source_mode is ReportSourceMode.LOCAL
        )
        self.external_radio.setChecked(
            settings.report_source_mode is ReportSourceMode.EXTERNAL
        )
        self.external_path.setText(settings.external_report_source or "")
        self._update_enabled_state()

    def show_catalog_result(self, message: str) -> None:
        self.feedback.setText(message)

    def set_candidate_testing(self, testing: bool) -> None:
        self._candidate_testing = testing
        self.test_button.setEnabled(not testing)
        self.test_button.setText("Testing…" if testing else "Test / Refresh")

    def update_exchange_status(self, lines: tuple[str, ...]) -> None:
        self.exchange_status.setText("\n".join(lines) if lines else "—")

    def set_exchange_connecting(self, connecting: bool) -> None:
        if connecting:
            self.set_exchange_operation_started("connect")
        else:
            self.reset_exchange_operation_buttons(connected=False)

    def set_exchange_operation_started(self, operation: str) -> None:
        self.exchange_disconnect_button.setEnabled(False)
        self.exchange_connect_button.setEnabled(False)
        if operation == "connect":
            self.exchange_connect_button.setText("Connecting…")
        elif operation == "disconnect":
            self.exchange_connect_button.setText("Disconnecting…")

    def reset_exchange_operation_buttons(self, *, connected: bool) -> None:
        self.exchange_connect_button.setText("Connect Exchange Online")
        self.exchange_connect_button.setEnabled(True)
        self.exchange_disconnect_button.setEnabled(connected)

    def set_graph_connecting(self, connecting: bool) -> None:
        connection = getattr(self, "_connection", None)
        state = (
            connection.state
            if connection is not None
            else GraphConnectionState.DISCONNECTED
        )
        sign_in_allowed = (
            not connecting
            and state
            in {
                GraphConnectionState.DISCONNECTED,
                GraphConnectionState.ERROR,
                GraphConnectionState.WRONG_TENANT,
            }
        )
        self.graph_connect_button.setEnabled(sign_in_allowed)
        self.graph_connect_button.setText(
            "Signing in…" if connecting else "Sign in with Microsoft"
        )

    def update_graph_connection(
        self,
        connection: GraphConnection,
        deployment: DeploymentConfig | None,
    ) -> None:
        self._deployment = deployment
        self.set_graph_connecting(connection.state is GraphConnectionState.CONNECTING)
        self._connection = connection
        self._refresh_graph_panel_text()

    def _refresh_graph_panel_text(self) -> None:
        deployment = self._deployment
        connection = getattr(self, "_connection", None)
        state = (
            connection.state
            if connection is not None
            else GraphConnectionState.DISCONNECTED
        )
        powershell_test = (
            connection is not None
            and connection.auth_mode is GraphAuthMode.POWERSHELL_TEST
        ) or deployment is None
        mode_label = (
            organization_label(deployment)
            if deployment is not None
            else "PowerShell test sign-in"
        )
        connection_label = _connection_label(state, not powershell_test)
        signed_in = "—"
        session = connection.session if connection is not None else None
        if session is not None and session.operator is not None:
            signed_in = (
                session.operator.user_principal_name
                or session.operator.display_name
                or "Unknown"
            )
        rows = [
            f"Mode: {mode_label}",
            f"Connection: {connection_label}",
        ]
        if session is not None:
            rows.append(f"Tenant: {session.tenant_id}")
        if signed_in != "—":
            rows.append(f"Signed in: {signed_in}")
        if session is not None and not powershell_test:
            granted = {capability.value for capability in session.granted_capabilities}
            rows.append(
                "Read-only capabilities: "
                f"Users {'✓' if 'users_read' in granted else '✕'} · "
                f"Entra devices {'✓' if 'entra_devices_read' in granted else '✕'} · "
                f"Intune {'✓' if 'intune_managed_devices_read' in granted else '✕'} · "
                f"Autopilot {'✓' if 'autopilot_devices_read' in granted else '✕'}"
            )
            rows.append(
                "Action permissions: "
                f"Revoke sessions {'✓' if 'user_revoke_sessions' in granted else '✕'} · "
                f"Disable users {'✓' if 'user_enable_disable_account' in granted else '✕'} · "
                f"Reset passwords {'✓' if 'user_reset_password' in granted else '✕'} · "
                f"Temporary Access Pass {'✓' if 'user_tap_readwrite' in granted else '✕'}"
            )
            rows.append(
                "Offboarding access cleanup: "
                f"Groups membership read {'✓' if 'group_members_read' in granted else '✕'} · "
                f"Groups metadata read {'✓' if 'groups_read' in granted else '✕'} · "
                f"Groups remove {'✓' if 'group_members_readwrite' in granted else '✕'} · "
                f"Licenses remove {'✓' if 'license_assignment_readwrite' in granted else '✕'}"
            )
            rows.append(
                "Advanced Offboarding: "
                f"Manager remove {'✓' if 'user_manager_readwrite' in granted else '✕'} · "
                f"Enterprise apps {'✓' if 'app_role_assignment_readwrite' in granted else '✕'} · "
                f"Access packages read {'✓' if 'entitlement_management_read' in granted else '✕'} · "
                f"remove {'✓' if 'entitlement_management_readwrite' in granted else '✕'} · "
                f"Directory roles read {'✓' if 'directory_role_assignment_read' in granted else '✕'} · "
                f"remove {'✓' if 'directory_role_assignment_readwrite' in granted else '✕'} · "
                f"PIM eligibility read {'✓' if 'role_eligibility_read' in granted else '✕'} · "
                f"remove {'✓' if 'role_eligibility_readwrite' in granted else '✕'}"
            )
            rows.append(
                "Optional Teams (not in default deployment registration): "
                f"ChatMessage.Send {'✓' if 'teams_chat_message_send' in granted else '✕'} · "
                f"Chat.ReadBasic {'✓' if 'teams_chat_read_basic' in granted else '✕'} · "
                f"Chat.ReadWrite (cleanup) "
                f"{'✓' if 'teams_chat_readwrite' in granted else '✕'}"
            )
        self.graph_status.setText("\n".join(rows))
        if powershell_test:
            self.graph_auth_note.setText(_POWERSHELL_TEST_AUTH_NOTE)
            self.graph_auth_note.show()
        else:
            self.graph_auth_note.hide()
        if connection is not None and connection.safe_message:
            self.graph_status.setText(
                self.graph_status.text() + f"\n{connection.safe_message}"
            )
        self.graph_connect_button.setEnabled(
            state
            in {
                GraphConnectionState.DISCONNECTED,
                GraphConnectionState.ERROR,
                GraphConnectionState.WRONG_TENANT,
            }
        )
        self.graph_sign_out_button.setEnabled(
            state
            in {
                GraphConnectionState.CONNECTED,
                GraphConnectionState.PERMISSION_LIMITED,
                GraphConnectionState.CONNECTING,
            }
        )
        teams_enabled = (
            not powershell_test
            and state is GraphConnectionState.CONNECTED
            and session is not None
        )
        self.teams_integration_test_button.setEnabled(teams_enabled)
        if self._teams_cleanup_panel is not None:
            from mono365.ui.teams_tap_cleanup_panel import TeamsTapCleanupPanel

            if isinstance(self._teams_cleanup_panel, TeamsTapCleanupPanel):
                self._teams_cleanup_panel.set_graph_connected(teams_enabled)
        if self._teams_tap_sharing_panel is not None:
            from mono365.ui.teams_tap_sharing_settings_panel import (
                TeamsTapSharingSettingsPanel,
            )

            if isinstance(self._teams_tap_sharing_panel, TeamsTapSharingSettingsPanel):
                self._teams_tap_sharing_panel.set_graph_connection(
                    connection,
                    self._deployment,
                )

    def _update_enabled_state(self) -> None:
        external = self.external_radio.isChecked()
        self.external_path.setEnabled(external)
        self.browse_button.setEnabled(external)

    def _browse(self, _checked: bool = False) -> None:
        initial = self.external_path.text().strip() or str(Path.home())
        selected = QFileDialog.getExistingDirectory(
            self,
            "Choose report source",
            initial,
        )
        if selected:
            self.external_path.setText(selected)
            self.feedback.clear()

    def _candidate_settings(self) -> AppSettings | None:
        if self.local_radio.isChecked():
            self.feedback.setText("Mono365 local report folder is valid.")
            return AppSettings(
                report_source_mode=ReportSourceMode.LOCAL,
                external_report_source=self.external_path.text().strip() or None,
                confirm_destructive_actions=self._confirm_destructive_actions,
            )

        raw_path = self.external_path.text().strip()
        if not raw_path:
            self.feedback.setText("Choose an external report folder.")
            return None

        directory = Path(raw_path).expanduser()
        try:
            if not directory.exists():
                self.feedback.setText("The selected folder does not exist.")
                return None
            if not directory.is_dir():
                self.feedback.setText("The selected path is not a directory.")
                return None
        except OSError as error:
            self.feedback.setText(f"The selected folder cannot be accessed: {error}")
            return None

        self.feedback.setText("External report folder is valid.")
        return AppSettings(
            report_source_mode=ReportSourceMode.EXTERNAL,
            external_report_source=str(directory),
            confirm_destructive_actions=self._confirm_destructive_actions,
        )

    def _test(self, _checked: bool = False) -> None:
        if self._candidate_testing:
            return
        candidate = self._candidate_settings()
        if candidate is not None:
            self.feedback.setText("Testing candidate report source…")
            self.test_requested.emit(candidate)

    def _save(self, _checked: bool = False) -> None:
        candidate = self._candidate_settings()
        if candidate is not None:
            self.save_requested.emit(candidate)
            self.feedback.setText("Report source saved. Refreshing catalog…")


_POWERSHELL_TEST_AUTH_NOTE = (
    "PowerShell test sign-in proves account connectivity only. Configure a Mono365 "
    "App Registration for deployment authentication and live target validation."
)


def _connection_label(state: GraphConnectionState, deployment_configured: bool) -> str:
    labels = {
        GraphConnectionState.NOT_CONFIGURED: "Disconnected",
        GraphConnectionState.DISCONNECTED: "Disconnected",
        GraphConnectionState.CONNECTING: "Connecting",
        GraphConnectionState.CONNECTED: "Connected",
        GraphConnectionState.PERMISSION_LIMITED: "Permission limited",
        GraphConnectionState.WRONG_TENANT: "Wrong tenant",
        GraphConnectionState.ERROR: "Error",
    }
    return labels[state]
