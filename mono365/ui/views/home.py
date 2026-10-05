"""Action-first administration launcher."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mono365.core.deployment import DeploymentConfig, tenant_header_label
from mono365.graph.auth_mode import GraphAuthMode
from mono365.graph.models import GraphConnection, GraphConnectionState
from mono365.reports.models import (
    CurrentSnapshotCatalog,
    FreshnessState,
    ReportSourceState,
)
from mono365.ui.widgets import StatusPanel


class HomeView(QWidget):
    refresh_requested = pyqtSignal()
    revoke_sessions_requested = pyqtSignal()
    disable_users_requested = pyqtSignal()
    reset_password_requested = pyqtSignal()
    create_tap_requested = pyqtSignal()
    offboard_users_requested = pyqtSignal()
    open_identity_requested = pyqtSignal()
    open_access_requested = pyqtSignal()
    open_devices_requested = pyqtSignal()
    open_tools_requested = pyqtSignal()
    open_exchange_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        heading = QLabel("Administration launcher")
        heading.setObjectName("PageTitle")
        subheading = QLabel(
            "Choose an operational action. Live Microsoft Graph is the source of truth; "
            "report snapshots are optional context."
        )
        subheading.setObjectName("Muted")
        subheading.setWordWrap(True)

        self.tenant_panel = StatusPanel("Tenant / Graph", "Disconnected", "Sign in from Settings")
        self.context_panel = StatusPanel(
            "Operational context",
            "No report snapshots",
            "Valid operating state without reports",
        )

        categories = QGridLayout()
        categories.setSpacing(12)
        categories.addWidget(self._category_card("Identity", "Users and sign-in operations", self.open_identity_requested), 0, 0)
        categories.addWidget(self._category_card("Access", "Groups, packages, permissions", self.open_access_requested), 0, 1)
        categories.addWidget(
            self._category_card(
                "Devices & Assets",
                "Intune devices and lightweight asset custody",
                self.open_devices_requested,
            ),
            1,
            0,
        )
        categories.addWidget(
            self._category_card(
                "Exchange",
                "Shared mailbox and recipient delegation",
                self.open_exchange_requested,
            ),
            1,
            1,
        )
        categories.addWidget(self._category_card("Tools", "Utilities and comparisons", self.open_tools_requested), 2, 0)

        quick = QLabel("Quick actions")
        quick.setObjectName("SectionTitle")
        self.revoke_button = QPushButton("Revoke user sessions")
        self.disable_button = QPushButton("Disable users")
        self.reset_password_button = QPushButton("Reset password")
        self.create_tap_button = QPushButton("Temporary Access Pass")
        self.offboard_button = QPushButton("Offboard users")
        quick_row = QHBoxLayout()
        quick_row.addWidget(self.offboard_button)
        quick_row.addWidget(self.revoke_button)
        quick_row.addWidget(self.disable_button)
        quick_row.addWidget(self.reset_password_button)
        quick_row.addWidget(self.create_tap_button)
        quick_row.addStretch()
        self.revoke_button.clicked.connect(self.revoke_sessions_requested.emit)
        self.disable_button.clicked.connect(self.disable_users_requested.emit)
        self.reset_password_button.clicked.connect(self.reset_password_requested.emit)
        self.create_tap_button.clicked.connect(self.create_tap_requested.emit)
        self.offboard_button.clicked.connect(self.offboard_users_requested.emit)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 30, 32, 30)
        layout.setSpacing(12)
        layout.addWidget(heading)
        layout.addWidget(subheading)
        layout.addSpacing(8)
        status_row = QHBoxLayout()
        status_row.addWidget(self.tenant_panel)
        status_row.addWidget(self.context_panel)
        layout.addLayout(status_row)
        layout.addSpacing(16)
        layout.addLayout(categories)
        layout.addSpacing(12)
        layout.addWidget(quick)
        layout.addLayout(quick_row)
        layout.addStretch()

    def _category_card(self, title: str, detail: str, signal) -> QFrame:
        frame = QFrame()
        frame.setObjectName("CategoryCard")
        frame_layout = QVBoxLayout(frame)
        frame_layout.addWidget(QLabel(title))
        muted = QLabel(detail)
        muted.setObjectName("Muted")
        muted.setWordWrap(True)
        frame_layout.addWidget(muted)
        button = QPushButton(f"Open {title}")
        button.clicked.connect(signal.emit)
        frame_layout.addWidget(button)
        return frame

    def update_graph_connection(
        self,
        connection: GraphConnection,
        deployment: DeploymentConfig | None,
    ) -> None:
        powershell_test = connection.auth_mode is GraphAuthMode.POWERSHELL_TEST
        session = connection.session
        tenant_label = tenant_header_label(
            deployment,
            session_tenant_id=session.tenant_id if session else None,
            powershell_test=powershell_test,
        )
        labels = {
            GraphConnectionState.NOT_CONFIGURED: "Disconnected",
            GraphConnectionState.DISCONNECTED: "Disconnected",
            GraphConnectionState.CONNECTING: "Connecting",
            GraphConnectionState.CONNECTED: "Connected",
            GraphConnectionState.PERMISSION_LIMITED: "Permission limited",
            GraphConnectionState.WRONG_TENANT: "Wrong tenant",
            GraphConnectionState.ERROR: "Error",
        }
        graph_value = labels[connection.state]
        if session and session.operator:
            username = session.operator.user_principal_name or session.operator.display_name
            if username:
                graph_value = f"{graph_value} · {username}"
        detail = (
            "PowerShell test sign-in (actions disabled)"
            if powershell_test
            else "Deployment MSAL · production actions when permitted"
        )
        if connection.state is GraphConnectionState.WRONG_TENANT:
            self.tenant_panel.set_content(
                "Wrong tenant",
                "Authenticated tenant was rejected",
            )
        else:
            self.tenant_panel.set_content(tenant_label, f"{graph_value}\n{detail}")
        actions_enabled = (
            session is not None
            and session.allows_production_actions
            and connection.state
            in {
                GraphConnectionState.CONNECTED,
                GraphConnectionState.PERMISSION_LIMITED,
            }
        )
        self.offboard_button.setEnabled(actions_enabled)
        self.revoke_button.setEnabled(actions_enabled)
        self.disable_button.setEnabled(actions_enabled)
        self.reset_password_button.setEnabled(actions_enabled)
        self.create_tap_button.setEnabled(actions_enabled)

    def set_refreshing(self, refreshing: bool) -> None:
        pass

    def update_catalog(self, catalog: CurrentSnapshotCatalog) -> None:
        if catalog.source_state is ReportSourceState.NOT_CONFIGURED:
            self.context_panel.set_content(
                "No report snapshots",
                "You can still run live actions",
            )
            return
        if catalog.source_state is ReportSourceState.UNAVAILABLE:
            self.context_panel.set_content(
                "Report source unavailable",
                "Live actions remain available",
            )
            return
        freshness = catalog.freshness(now=catalog.scanned_at)
        freshness_label = {
            FreshnessState.NO_DATA: "No data",
            FreshnessState.FRESH: "Fresh",
            FreshnessState.AGING: "Aging",
            FreshnessState.STALE: "Stale",
        }[freshness]
        self.context_panel.set_content(
            f"{catalog.family_count} report families · {freshness_label}",
            "Optional operational context only",
        )
