"""Operations dashboard landing view."""

from __future__ import annotations

from datetime import datetime

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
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

    def __init__(self) -> None:
        super().__init__()
        heading = QLabel("Operations overview")
        heading.setObjectName("PageTitle")
        self.refresh_button = QPushButton("Refresh reports")
        self.refresh_button.clicked.connect(self.refresh_requested.emit)
        heading_row = QHBoxLayout()
        heading_row.addWidget(heading)
        heading_row.addStretch()
        heading_row.addWidget(self.refresh_button)

        subheading = QLabel(
            "Connect a tenant and report source to begin. "
            "No operational data is simulated."
        )
        subheading.setObjectName("Muted")

        status_grid = QGridLayout()
        status_grid.setSpacing(12)
        self.tenant_panel = StatusPanel(
            "Tenant",
            "No tenant connected",
            "Live target not configured",
        )
        self.graph_panel = StatusPanel(
            "Graph connection",
            "Disconnected",
            "No authentication attempted",
        )
        status_grid.addWidget(self.tenant_panel, 0, 0)
        status_grid.addWidget(self.graph_panel, 0, 1)
        self.report_source_panel = StatusPanel(
            "Report source",
            "Not configured",
            "Snapshots provide context only",
        )
        status_grid.addWidget(self.report_source_panel, 1, 0)
        self.report_freshness_panel = StatusPanel(
            "Report freshness",
            "No data",
            "No compatible snapshots found",
        )
        status_grid.addWidget(self.report_freshness_panel, 1, 1)
        status_grid.addWidget(
            StatusPanel("Recent operations", "No operations", "Audit results will appear here"),
            2,
            0,
        )
        status_grid.addWidget(
            StatusPanel(
                "Quick actions",
                "Not available",
                "Actions require live validation",
            ),
            2,
            1,
        )
        self.catalog_summary = QLabel("Report catalog has not been refreshed.")
        self.catalog_summary.setObjectName("Muted")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 30, 32, 30)
        layout.setSpacing(8)
        layout.addLayout(heading_row)
        layout.addWidget(subheading)
        layout.addSpacing(14)
        layout.addLayout(status_grid)
        layout.addWidget(self.catalog_summary)
        layout.addStretch()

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
        if deployment is None and session is None:
            self.tenant_panel.set_content("Not connected", "Sign in with Microsoft")
            self.graph_panel.set_content(
                "Disconnected",
                "Coco-compatible test sign-in available",
            )
            return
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
        session = connection.session
        username = None
        if session is not None and session.operator is not None:
            username = (
                session.operator.user_principal_name
                or session.operator.display_name
            )
        graph_detail = connection.safe_message or "No authentication attempted"
        if username:
            graph_detail = username
        elif connection.state is GraphConnectionState.DISCONNECTED:
            graph_detail = "Sign in from Settings to validate targets"
        elif connection.state is GraphConnectionState.PERMISSION_LIMITED:
            graph_detail = "Some read-only capabilities are unavailable"

        if connection.state is GraphConnectionState.WRONG_TENANT:
            self.tenant_panel.set_content(
                "Mismatch",
                "Authenticated tenant was rejected",
            )
        else:
            detail = (
                "Coco-compatible PowerShell test sign-in"
                if powershell_test
                else "Tenant-bound deployment identity"
            )
            self.tenant_panel.set_content(tenant_label, detail)
        self.graph_panel.set_content(graph_value, graph_detail)

    def set_refreshing(self, refreshing: bool) -> None:
        self.refresh_button.setEnabled(not refreshing)
        self.refresh_button.setText("Refreshing…" if refreshing else "Refresh reports")

    def update_catalog(self, catalog: CurrentSnapshotCatalog) -> None:
        self.set_refreshing(False)
        if catalog.source_state is ReportSourceState.NOT_CONFIGURED:
            self.report_source_panel.set_content(
                "Not configured",
                "Choose a report folder in Settings.",
            )
            self.report_freshness_panel.set_content("No data", "Report source not configured")
        elif catalog.source_state is ReportSourceState.UNAVAILABLE:
            self.report_source_panel.set_content(
                "Source unavailable",
                str(catalog.source_directory or "Configured folder cannot be accessed"),
            )
            self.report_freshness_panel.set_content(
                "Unavailable",
                "The configured report folder cannot be scanned.",
            )
        else:
            source_detail = (
                str(catalog.source_directory)
                if catalog.source_label == "Shared reports"
                else f"{catalog.family_count} report families"
            )
            self.report_source_panel.set_content(catalog.source_label, source_detail)
            freshness = catalog.freshness(now=catalog.scanned_at)
            freshness_label = {
                FreshnessState.NO_DATA: "No data",
                FreshnessState.FRESH: "Fresh",
                FreshnessState.AGING: "Aging",
                FreshnessState.STALE: "Stale",
            }[freshness]
            newest = catalog.newest_snapshot_timestamp
            freshness_detail = (
                f"Newest snapshot: {_format_timestamp(newest)}"
                if newest is not None
                else "No compatible snapshots found"
            )
            self.report_freshness_panel.set_content(
                freshness_label,
                freshness_detail,
            )

        self.catalog_summary.setText(
            f"{catalog.family_count} families · "
            f"{catalog.total_compatible_snapshots} compatible snapshots · "
            f"Last refresh {_format_timestamp(catalog.scanned_at)}"
        )


def _format_timestamp(value: datetime | None) -> str:
    if value is None:
        return "Unavailable"
    return f"{value.day} {value.strftime('%b %Y · %H:%M')}"
