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

from mono365.ui.views.manage_group_memberships import ManageGroupMembershipsView


class AccessHubPage(QWidget):
    manage_group_memberships_requested = pyqtSignal()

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
        manage_card = self._utility_card(
            "Manage Group Memberships",
            "Resolve users in the action, then add or remove direct group memberships.",
            self.manage_group_memberships_requested.emit,
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 30, 32, 30)
        layout.setSpacing(12)
        layout.addWidget(title)
        layout.addWidget(description)
        layout.addWidget(manage_card)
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

    def __init__(self) -> None:
        super().__init__()
        self._stack = QStackedWidget()
        self._hub = AccessHubPage()
        self.manage_group_memberships_view = ManageGroupMembershipsView()
        self._stack.addWidget(self._hub)
        self._stack.addWidget(self.manage_group_memberships_view)
        self._hub.manage_group_memberships_requested.connect(
            lambda: self._stack.setCurrentWidget(self.manage_group_memberships_view)
        )
        self.manage_group_memberships_view.back_requested.connect(
            self._leave_manage_group_memberships
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._stack)

    def open_manage_group_memberships(self) -> None:
        self._stack.setCurrentWidget(self.manage_group_memberships_view)
        self.manage_group_memberships_view.show_users_page()

    def _leave_manage_group_memberships(self) -> None:
        self.manage_group_memberships_view.on_page_hidden()
        self._stack.setCurrentWidget(self._hub)
