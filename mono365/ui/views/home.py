"""Action-first administration launcher."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mono365.core.deployment import DeploymentConfig
from mono365.graph.models import GraphConnection, GraphConnectionState
from mono365.reports.models import CurrentSnapshotCatalog
from mono365.ui.theme import COLORS
from mono365.ui.widgets import ActionCard, PageHeader

_HOME_COLUMNS_WIDE = 3
_HOME_COLUMNS_NARROW = 2
_WIDE_BREAKPOINT_PX = 980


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
        self._columns = _HOME_COLUMNS_WIDE
        header = PageHeader(
            "Home",
            "Choose an operational action. Live Microsoft Graph is the source of truth; "
            "report snapshots are optional context.",
        )

        self._identity_card = ActionCard(
            "Identity",
            "Users and sign-in operations",
            icon_name="user",
            accent=COLORS["accent"],
        )
        self._access_card = ActionCard(
            "Access",
            "Groups, packages, permissions",
            icon_name="key",
            accent=COLORS["teal"],
        )
        self._devices_card = ActionCard(
            "Devices & Assets",
            "Intune devices and lightweight asset custody",
            icon_name="laptop",
            accent="#7BA6E8",
        )
        self._exchange_card = ActionCard(
            "Exchange",
            "Shared mailbox and recipient delegation",
            icon_name="envelope-simple",
            accent=COLORS["accent_secondary"],
        )
        self._tools_card = ActionCard(
            "Tools",
            "Utilities and comparisons",
            icon_name="wrench",
            accent=COLORS["muted"],
        )
        self._cards = (
            self._identity_card,
            self._access_card,
            self._devices_card,
            self._exchange_card,
            self._tools_card,
        )
        self._identity_card.clicked.connect(self.open_identity_requested.emit)
        self._access_card.clicked.connect(self.open_access_requested.emit)
        self._devices_card.clicked.connect(self.open_devices_requested.emit)
        self._exchange_card.clicked.connect(self.open_exchange_requested.emit)
        self._tools_card.clicked.connect(self.open_tools_requested.emit)

        self._grid = QGridLayout()
        self._grid.setSpacing(12)
        self._place_cards(self._columns)

        frequent = QLabel("FREQUENTLY USED")
        frequent.setObjectName("SectionTitle")
        self.revoke_button = QPushButton("Revoke user sessions")
        self.disable_button = QPushButton("Disable users")
        self.reset_password_button = QPushButton("Reset password")
        self.create_tap_button = QPushButton("Temporary Access Pass")
        self.offboard_button = QPushButton("Offboard users")
        self.offboard_button.setObjectName("DestructiveAction")
        quick_row = QHBoxLayout()
        quick_row.setSpacing(8)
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
        layout.setContentsMargins(24, 22, 24, 24)
        layout.setSpacing(12)
        layout.addWidget(header)
        layout.addLayout(self._grid)
        layout.addSpacing(8)
        layout.addWidget(frequent)
        layout.addLayout(quick_row)
        layout.addStretch()

    def _place_cards(self, columns: int) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                self._grid.removeWidget(widget)
        for column in range(max(columns, _HOME_COLUMNS_WIDE)):
            self._grid.setColumnStretch(column, 1 if column < columns else 0)
        for index, card in enumerate(self._cards):
            self._grid.addWidget(card, index // columns, index % columns)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        columns = (
            _HOME_COLUMNS_WIDE
            if self.width() >= _WIDE_BREAKPOINT_PX
            else _HOME_COLUMNS_NARROW
        )
        if columns != self._columns:
            self._columns = columns
            self._place_cards(columns)

    def update_graph_connection(
        self,
        connection: GraphConnection,
        deployment: DeploymentConfig | None,
    ) -> None:
        del deployment
        session = connection.session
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
        del refreshing

    def update_catalog(self, catalog: CurrentSnapshotCatalog) -> None:
        del catalog
