"""Access administration hub."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from mono365.ui.views.manage_access_packages import ManageAccessPackagesView
from mono365.ui.views.manage_group_memberships import ManageGroupMembershipsView


class AccessHubPage(QWidget):
    manage_group_memberships_requested = pyqtSignal()
    manage_access_packages_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        title = QLabel("Access")
        title.setObjectName("PageTitle")
        description = QLabel(
            "Group membership and access administration with live validation, "
            "preview, and explicit confirmation."
        )
        description.setObjectName("Muted")
        description.setWordWrap(True)
        manage_groups_card = self._utility_card(
            "Manage Group Memberships",
            "Resolve users in the action, then add or remove direct group memberships.",
            self.manage_group_memberships_requested.emit,
        )
        manage_packages_card = self._utility_card(
            "Manage Access Packages",
            "Resolve users, then assign or remove Microsoft Entra "
            "Entitlement Management access packages.",
            self.manage_access_packages_requested.emit,
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 30, 32, 30)
        layout.setSpacing(12)
        layout.addWidget(title)
        layout.addWidget(description)
        layout.addWidget(manage_groups_card)
        layout.addWidget(manage_packages_card)
        layout.addStretch()

    def _utility_card(self, title: str, detail: str, handler) -> QFrame:
        frame = QFrame()
        frame.setObjectName("Panel")
        heading = QLabel(title)
        heading.setObjectName("PanelValue")
        body = QLabel(detail)
        body.setObjectName("Muted")
        body.setWordWrap(True)
        button = QPushButton("Open")
        button.clicked.connect(handler)
        inner = QVBoxLayout(frame)
        inner.setContentsMargins(16, 14, 16, 14)
        inner.setSpacing(8)
        inner.addWidget(heading)
        inner.addWidget(body)
        inner.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
        return frame


class AccessView(QWidget):
    """Stacked Access hub and workflow pages."""

    workflow_open_requested = pyqtSignal(str)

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

    def open_manage_group_memberships(self) -> None:
        self._stack.setCurrentWidget(self.manage_group_memberships_view)
        self.manage_group_memberships_view.show_users_page()

    def open_manage_access_packages(self) -> None:
        self._stack.setCurrentWidget(self.manage_access_packages_view)
        self.manage_access_packages_view.show_users_page()

    def _leave_manage_group_memberships(self) -> None:
        self.manage_group_memberships_view.on_page_hidden()
        self._stack.setCurrentWidget(self._hub)

    def _leave_manage_access_packages(self) -> None:
        self.manage_access_packages_view.on_page_hidden()
        self._stack.setCurrentWidget(self._hub)
