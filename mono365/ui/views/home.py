"""Operations dashboard landing view."""

from __future__ import annotations

from PyQt6.QtWidgets import QGridLayout, QLabel, QVBoxLayout, QWidget

from mono365.ui.widgets import StatusPanel


class HomeView(QWidget):
    def __init__(self) -> None:
        super().__init__()
        heading = QLabel("Operations overview")
        heading.setObjectName("PageTitle")
        subheading = QLabel(
            "Connect a tenant and report source to begin. "
            "No operational data is simulated."
        )
        subheading.setObjectName("Muted")

        status_grid = QGridLayout()
        status_grid.setSpacing(12)
        status_grid.addWidget(
            StatusPanel("Tenant", "No tenant connected", "Live target not configured"),
            0,
            0,
        )
        status_grid.addWidget(
            StatusPanel("Graph connection", "Disconnected", "No authentication attempted"),
            0,
            1,
        )
        status_grid.addWidget(
            StatusPanel("Report source", "Not configured", "Snapshots provide context only"),
            1,
            0,
        )
        status_grid.addWidget(
            StatusPanel("Report freshness", "Unavailable", "No compatible reports discovered"),
            1,
            1,
        )
        status_grid.addWidget(
            StatusPanel("Recent operations", "No operations", "Audit results will appear here"),
            2,
            0,
        )
        status_grid.addWidget(
            StatusPanel("Quick actions", "Not available in v0.1", "Actions require live validation"),
            2,
            1,
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 30, 32, 30)
        layout.setSpacing(8)
        layout.addWidget(heading)
        layout.addWidget(subheading)
        layout.addSpacing(14)
        layout.addLayout(status_grid)
        layout.addStretch()
