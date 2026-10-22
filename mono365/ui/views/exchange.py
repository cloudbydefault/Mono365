"""Exchange Online administration hub."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QGridLayout,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from mono365.ui.theme import COLORS
from mono365.ui.views.shared_mailbox_permissions import SharedMailboxPermissionsView
from mono365.ui.widgets import ActionCard, PageHeader


class ExchangeHubPage(QWidget):
    shared_mailbox_permissions_requested = pyqtSignal()
    distribution_list_permissions_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        header = PageHeader(
            "Exchange",
            "Exchange Online operations that require PowerShell where Microsoft "
            "Graph is not sufficient.",
        )
        self.shared_card = ActionCard(
            "Shared mailbox permissions",
            "Grant or remove Full Access, Send As, and Send on Behalf for "
            "shared mailboxes and user delegates.",
            icon_name="envelope-simple",
            accent=COLORS["accent_secondary"],
        )
        self.shared_card.clicked.connect(self.shared_mailbox_permissions_requested.emit)
        self.dl_card = ActionCard(
            "Distribution List members",
            "Add or remove users as members of Exchange distribution lists and "
            "supported mail-enabled security groups.",
            icon_name="user-plus",
            accent=COLORS["teal"],
        )
        self.dl_card.clicked.connect(self.distribution_list_permissions_requested.emit)
        grid = QGridLayout()
        grid.setSpacing(12)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.addWidget(self.shared_card, 0, 0)
        grid.addWidget(self.dl_card, 0, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.setSpacing(12)
        layout.addWidget(header)
        layout.addLayout(grid)
        layout.addStretch()


class ExchangeView(QWidget):
    studio_requested = pyqtSignal()
    distribution_list_studio_requested = pyqtSignal()
    nested_context_changed = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._stack = QStackedWidget()
        self._hub = ExchangeHubPage()
        self.shared_mailbox_permissions_view = SharedMailboxPermissionsView()
        self._stack.addWidget(self._hub)
        self._stack.addWidget(self.shared_mailbox_permissions_view)
        self._hub.shared_mailbox_permissions_requested.connect(self.studio_requested.emit)
        self._hub.distribution_list_permissions_requested.connect(
            self.distribution_list_studio_requested.emit
        )
        self.shared_mailbox_permissions_view.back_requested.connect(self._show_hub)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._stack)

    def nested_leaf(self) -> str:
        if self._stack.currentWidget() is self.shared_mailbox_permissions_view:
            return "Shared mailbox permissions"
        return ""

    def open_shared_mailbox_permissions(self) -> None:
        self.studio_requested.emit()

    def open_distribution_list_permissions(self) -> None:
        self.distribution_list_studio_requested.emit()

    def _show_hub(self) -> None:
        self._stack.setCurrentWidget(self._hub)
        self.nested_context_changed.emit()
