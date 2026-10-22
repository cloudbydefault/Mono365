"""Access administration hub."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QGridLayout,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from mono365.ui.theme import COLORS
from mono365.ui.views.manage_access_packages import ManageAccessPackagesView
from mono365.ui.views.manage_group_memberships import ManageGroupMembershipsView
from mono365.ui.widgets import ActionCard, PageHeader


class AccessHubPage(QWidget):
    manage_group_memberships_requested = pyqtSignal()
    manage_access_packages_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        header = PageHeader(
            "Access",
            "Group membership and access administration with live validation, "
            "preview, and explicit confirmation.",
        )
        groups_card = ActionCard(
            "Manage Group Memberships",
            "Resolve users, then add or remove direct group memberships.",
            icon_name="user-plus",
            accent=COLORS["teal"],
        )
        groups_card.clicked.connect(self.manage_group_memberships_requested.emit)
        packages_card = ActionCard(
            "Manage Access Packages",
            "Assign or remove Microsoft Entra Entitlement Management packages.",
            icon_name="key",
            accent=COLORS["accent_secondary"],
        )
        packages_card.clicked.connect(self.manage_access_packages_requested.emit)
        grid = QGridLayout()
        grid.setSpacing(12)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.addWidget(groups_card, 0, 0)
        grid.addWidget(packages_card, 0, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.setSpacing(12)
        layout.addWidget(header)
        layout.addLayout(grid)
        layout.addStretch()


class AccessView(QWidget):
    """Stacked Access hub and workflow pages."""

    workflow_open_requested = pyqtSignal(str)
    nested_context_changed = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._stack = QStackedWidget()
        self._hub = AccessHubPage()
        self.manage_group_memberships_view = ManageGroupMembershipsView()
        self.manage_access_packages_view = ManageAccessPackagesView()
        self._stack.addWidget(self._hub)
        self._stack.addWidget(self.manage_group_memberships_view)
        self._stack.addWidget(self.manage_access_packages_view)
        self._hub.manage_group_memberships_requested.connect(
            lambda: self.workflow_open_requested.emit("manage_group_memberships")
        )
        self._hub.manage_access_packages_requested.connect(
            lambda: self.workflow_open_requested.emit("manage_access_packages")
        )
        self.manage_group_memberships_view.back_requested.connect(
            self._leave_manage_group_memberships
        )
        self.manage_access_packages_view.back_requested.connect(
            self._leave_manage_access_packages
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._stack)

    def nested_leaf(self) -> str:
        current = self._stack.currentWidget()
        if current is self.manage_group_memberships_view:
            return "Manage Group Memberships"
        if current is self.manage_access_packages_view:
            return "Manage Access Packages"
        return ""

    def open_manage_group_memberships(self) -> None:
        self._stack.setCurrentWidget(self.manage_group_memberships_view)
        self.manage_group_memberships_view.show_users_page()
        self.nested_context_changed.emit()

    def open_manage_access_packages(self) -> None:
        self._stack.setCurrentWidget(self.manage_access_packages_view)
        self.manage_access_packages_view.show_users_page()
        self.nested_context_changed.emit()

    def _leave_manage_group_memberships(self) -> None:
        self.manage_group_memberships_view.on_page_hidden()
        self._stack.setCurrentWidget(self._hub)
        self.nested_context_changed.emit()

    def _leave_manage_access_packages(self) -> None:
        self.manage_access_packages_view.on_page_hidden()
        self._stack.setCurrentWidget(self._hub)
        self.nested_context_changed.emit()
