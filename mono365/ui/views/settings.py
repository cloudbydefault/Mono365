from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from mono365.core.paths import AppPaths
from mono365.core.settings import AppSettings, ReportSourceMode
from mono365.graph.models import GraphConnection, GraphConnectionState


class SettingsView(QWidget):
    """Minimal report-source configuration view."""

    save_requested = pyqtSignal(object)
    test_requested = pyqtSignal(object)
    graph_save_requested = pyqtSignal(str, str)
    graph_connect_requested = pyqtSignal()
    graph_sign_out_requested = pyqtSignal()

    def __init__(self, paths: AppPaths, settings: AppSettings) -> None:
        super().__init__()
        self._paths = paths

        heading = QLabel("Settings")
        heading.setObjectName("PageTitle")
        description = QLabel(
            "Choose where Mono365 discovers current report snapshots. "
            "Discovery is read-only and does not load CSV rows."
        )
        description.setObjectName("Muted")
        description.setWordWrap(True)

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
        graph_layout.setSpacing(10)
        graph_title = QLabel("MICROSOFT GRAPH CONNECTION")
        graph_title.setObjectName("PanelTitle")
        graph_layout.addWidget(graph_title)
        graph_help = QLabel(
            "Tenant-bound public-client sign-in. Tokens remain in memory and "
            "only read-only validation permissions are requested."
        )
        graph_help.setObjectName("Muted")
        graph_help.setWordWrap(True)
        graph_layout.addWidget(graph_help)
        self.graph_tenant_id = QLineEdit()
        self.graph_tenant_id.setPlaceholderText("Tenant ID (GUID)")
        self.graph_client_id = QLineEdit()
        self.graph_client_id.setPlaceholderText("Application / Client ID (GUID)")
        graph_layout.addWidget(self.graph_tenant_id)
        graph_layout.addWidget(self.graph_client_id)
        self.graph_status = QLabel("Graph is not configured.")
        self.graph_status.setObjectName("Muted")
        self.graph_status.setWordWrap(True)
        graph_layout.addWidget(self.graph_status)
        graph_actions = QHBoxLayout()
        graph_actions.addStretch()
        self.graph_save_button = QPushButton("Save configuration")
        self.graph_connect_button = QPushButton("Sign in")
        self.graph_sign_out_button = QPushButton("Sign out")
        graph_actions.addWidget(self.graph_save_button)
        graph_actions.addWidget(self.graph_connect_button)
        graph_actions.addWidget(self.graph_sign_out_button)
        graph_layout.addLayout(graph_actions)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 30, 32, 30)
        layout.setSpacing(8)
        layout.addWidget(heading)
        layout.addWidget(description)
        layout.addSpacing(14)
        layout.addWidget(panel)
        layout.addWidget(graph_panel)
        layout.addStretch()

        self.local_radio.toggled.connect(self._update_enabled_state)
        self.external_radio.toggled.connect(self._update_enabled_state)
        self.browse_button.clicked.connect(self._browse)
        self.test_button.clicked.connect(self._test)
        self.save_button.clicked.connect(self._save)
        self.graph_save_button.clicked.connect(self._save_graph)
        self.graph_connect_button.clicked.connect(
            self.graph_connect_requested.emit
        )
        self.graph_sign_out_button.clicked.connect(
            self.graph_sign_out_requested.emit
        )
        self._candidate_testing = False
        self.set_settings(settings)

    def set_settings(self, settings: AppSettings) -> None:
        self._confirm_destructive_actions = settings.confirm_destructive_actions
        self.local_radio.setChecked(
            settings.report_source_mode is ReportSourceMode.LOCAL
        )
        self.external_radio.setChecked(
            settings.report_source_mode is ReportSourceMode.EXTERNAL
        )
        self.external_path.setText(settings.external_report_source or "")
        self.graph_tenant_id.setText(settings.graph_tenant_id or "")
        self.graph_client_id.setText(settings.graph_client_id or "")
        self._update_enabled_state()

    def show_catalog_result(self, message: str) -> None:
        self.feedback.setText(message)

    def set_candidate_testing(self, testing: bool) -> None:
        self._candidate_testing = testing
        self.test_button.setEnabled(not testing)
        self.test_button.setText("Testing…" if testing else "Test / Refresh")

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
                graph_tenant_id=self.graph_tenant_id.text().strip() or None,
                graph_client_id=self.graph_client_id.text().strip() or None,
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
            graph_tenant_id=self.graph_tenant_id.text().strip() or None,
            graph_client_id=self.graph_client_id.text().strip() or None,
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

    def _save_graph(self, _checked: bool = False) -> None:
        self.graph_save_requested.emit(
            self.graph_tenant_id.text().strip(),
            self.graph_client_id.text().strip(),
        )

    def set_graph_connecting(self, connecting: bool) -> None:
        self.graph_connect_button.setEnabled(not connecting)
        self.graph_connect_button.setText("Signing in…" if connecting else "Sign in")

    def update_graph_connection(self, connection: GraphConnection) -> None:
        self.set_graph_connecting(False)
        state_labels = {
            GraphConnectionState.NOT_CONFIGURED: "Not configured",
            GraphConnectionState.DISCONNECTED: "Disconnected",
            GraphConnectionState.CONNECTING: "Connecting",
            GraphConnectionState.CONNECTED: "Connected",
            GraphConnectionState.PERMISSION_LIMITED: "Permission limited",
            GraphConnectionState.WRONG_TENANT: "Wrong tenant",
            GraphConnectionState.ERROR: "Error",
        }
        lines = [f"Graph connection: {state_labels[connection.state]}"]
        session = connection.session
        if session is not None:
            lines.append(f"Tenant: {session.tenant_id}")
            operator = session.operator
            if operator is not None:
                lines.append(
                    f"Signed in: "
                    f"{operator.user_principal_name or operator.display_name or 'Unknown'}"
                )
            granted = {capability.value for capability in session.granted_capabilities}
            lines.append(
                "Read-only capabilities: "
                f"Users {'✓' if 'users_read' in granted else '✕'} · "
                f"Entra devices {'✓' if 'entra_devices_read' in granted else '✕'} · "
                f"Intune {'✓' if 'intune_managed_devices_read' in granted else '✕'} · "
                f"Autopilot {'✓' if 'autopilot_devices_read' in granted else '✕'}"
            )
        if connection.safe_message:
            lines.append(connection.safe_message)
        self.graph_status.setText("\n".join(lines))
