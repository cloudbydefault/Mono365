"""Tools utilities hub."""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from mono365.ui.views.compare_entra_roles import CompareEntraRolesView
from mono365.ui.views.compare_user_groups import CompareUserGroupsView
from mono365.ui.views.resolve_devices import ResolveDevicesView
from mono365.ui.views.resolve_upns import ResolveUpnsView


class ToolsHubPage(QWidget):
    compare_groups_requested = pyqtSignal()
    compare_entra_roles_requested = pyqtSignal()
    resolve_upns_requested = pyqtSignal()
    resolve_devices_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        title = QLabel("Tools")
        title.setObjectName("PageTitle")
        description = QLabel(
            "Operational utilities for live Microsoft Graph data. "
            "Comparisons use immutable object IDs and direct memberships only."
        )
        description.setObjectName("Muted")
        description.setWordWrap(True)
        resolve_card = self._utility_card(
            "Resolve UPNs",
            "Paste display names, UPNs, emails or object IDs and resolve their "
            "current live Microsoft Entra UPNs.",
            self.resolve_upns_requested.emit,
        )
        devices_card = self._utility_card(
            "Resolve Devices / Serials",
            "Paste serial numbers, Intune device names, managed names or UPNs and "
            "resolve current live device identities.",
            self.resolve_devices_requested.emit,
        )
        compare_card = self._utility_card(
            "Compare User Groups",
            "Compare direct group memberships between two live users.",
            self.compare_groups_requested.emit,
        )
        roles_card = self._utility_card(
            "Compare Entra Roles",
            "Compare active and PIM-eligible Entra directory roles between two live users.",
            self.compare_entra_roles_requested.emit,
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 30, 32, 30)
        layout.setSpacing(12)
        layout.addWidget(title)
        layout.addWidget(description)
        layout.addWidget(resolve_card)
        layout.addWidget(devices_card)
        layout.addWidget(compare_card)
        layout.addWidget(roles_card)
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


class ToolsView(QWidget):
    """Stacked Tools hub and utility pages."""

    def __init__(self) -> None:
        super().__init__()
        self._leave_resolve_upns_hook: Callable[[], None] | None = None
        self._leave_resolve_devices_hook: Callable[[], None] | None = None
        self._stack = QStackedWidget()
        self._hub = ToolsHubPage()
        self.resolve_upns_view = ResolveUpnsView()
        self.resolve_devices_view = ResolveDevicesView()
        self.compare_groups_view = CompareUserGroupsView()
        self.compare_entra_roles_view = CompareEntraRolesView()
        self._stack.addWidget(self._hub)
        self._stack.addWidget(self.resolve_upns_view)
        self._stack.addWidget(self.resolve_devices_view)
        self._stack.addWidget(self.compare_groups_view)
        self._stack.addWidget(self.compare_entra_roles_view)
        self._hub.resolve_upns_requested.connect(
            lambda: self._stack.setCurrentWidget(self.resolve_upns_view)
        )
        self._hub.resolve_devices_requested.connect(
            lambda: self._stack.setCurrentWidget(self.resolve_devices_view)
        )
        self._hub.compare_groups_requested.connect(
            lambda: self._stack.setCurrentWidget(self.compare_groups_view)
        )
        self.resolve_upns_view.back_requested.connect(self._leave_resolve_upns)
        self.resolve_devices_view.back_requested.connect(self._leave_resolve_devices)
        self.compare_groups_view.back_requested.connect(
            lambda: self._stack.setCurrentWidget(self._hub)
        )
        self._hub.compare_entra_roles_requested.connect(
            lambda: self._stack.setCurrentWidget(self.compare_entra_roles_view)
        )
        self.compare_entra_roles_view.back_requested.connect(
            lambda: self._stack.setCurrentWidget(self._hub)
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._stack)

    def set_leave_resolve_upns_hook(self, hook: Callable[[], None] | None) -> None:
        self._leave_resolve_upns_hook = hook

    def set_leave_resolve_devices_hook(
        self,
        hook: Callable[[], None] | None,
    ) -> None:
        self._leave_resolve_devices_hook = hook

    def _leave_resolve_upns(self) -> None:
        if self._leave_resolve_upns_hook is not None:
            self._leave_resolve_upns_hook()
        self._stack.setCurrentWidget(self._hub)

    def _leave_resolve_devices(self) -> None:
        if self._leave_resolve_devices_hook is not None:
            self._leave_resolve_devices_hook()
        self._stack.setCurrentWidget(self._hub)

    def open_resolve_upns(self) -> None:
        self._stack.setCurrentWidget(self.resolve_upns_view)

    def open_resolve_devices(self) -> None:
        self._stack.setCurrentWidget(self.resolve_devices_view)

    def open_compare_groups(self) -> None:
        self.compare_groups_view.begin_new_operation()
        self._stack.setCurrentWidget(self.compare_groups_view)

    def open_compare_entra_roles(self) -> None:
        self._stack.setCurrentWidget(self.compare_entra_roles_view)
