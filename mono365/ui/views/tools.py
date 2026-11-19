"""Tools utilities hub."""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QGridLayout,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from mono365.ui.theme import COLORS
from mono365.ui.views.compare_entra_roles import CompareEntraRolesView
from mono365.ui.views.compare_user_groups import CompareUserGroupsView
from mono365.ui.views.resolve_devices import ResolveDevicesView
from mono365.ui.views.resolve_upns import ResolveUpnsView
from mono365.ui.views.tap_management import TapManagementView
from mono365.ui.views.tap_revoke import TapRevokeView
from mono365.ui.views.teams_chat_export import TeamsChatExportView
from mono365.ui.widgets import ActionCard, PageHeader


class ToolsHubPage(QWidget):
    compare_groups_requested = pyqtSignal()
    compare_entra_roles_requested = pyqtSignal()
    resolve_upns_requested = pyqtSignal()
    resolve_devices_requested = pyqtSignal()
    revoke_tap_requested = pyqtSignal()
    tap_management_requested = pyqtSignal()
    export_teams_chats_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        header = PageHeader(
            "Tools",
            "Operational utilities for live Microsoft Graph data. "
            "Comparisons use immutable object IDs and direct memberships only.",
        )
        self.resolve_upns_card = ActionCard(
            "Resolve UPNs",
            "Paste display names, UPNs, emails or object IDs and resolve their "
            "current live Microsoft Entra UPNs.",
            icon_name="clipboard-text",
            accent=COLORS["accent"],
        )
        self.resolve_upns_card.clicked.connect(self.resolve_upns_requested.emit)
        self.resolve_devices_card = ActionCard(
            "Resolve Devices / Serials",
            "Paste serial numbers, Intune device names, managed names or UPNs and "
            "resolve current live device identities.",
            icon_name="laptop",
            accent="#7BA6E8",
        )
        self.resolve_devices_card.clicked.connect(self.resolve_devices_requested.emit)
        self.compare_groups_card = ActionCard(
            "Compare User Groups",
            "Compare direct group memberships between two live users.",
            icon_name="user-plus",
            accent=COLORS["teal"],
        )
        self.compare_groups_card.clicked.connect(self.compare_groups_requested.emit)
        self.compare_roles_card = ActionCard(
            "Compare Entra Roles",
            "Compare active and PIM-eligible Entra directory roles between two live users.",
            icon_name="key",
            accent=COLORS["accent_secondary"],
        )
        self.compare_roles_card.clicked.connect(self.compare_entra_roles_requested.emit)
        self.revoke_tap_card = ActionCard(
            "Revoke Temporary Access Pass",
            "Verify a user, review TAP metadata, and revoke the authentication "
            "method through Microsoft Graph.",
            icon_name="key",
            accent=COLORS["warning"],
        )
        self.revoke_tap_card.clicked.connect(self.revoke_tap_requested.emit)
        self.tap_management_card = ActionCard(
            "TAP Management",
            "Review live TAP metadata and locally tracked Teams cleanup records "
            "for users you explicitly resolve.",
            icon_name="clipboard-text",
            accent=COLORS["accent"],
        )
        self.tap_management_card.clicked.connect(self.tap_management_requested.emit)
        self.export_teams_chats_card = ActionCard(
            "Export Teams Chats",
            "Export a selected user's available Microsoft Teams conversations "
            "with configurable date ranges.",
            icon_name="envelope-simple",
            accent=COLORS["teal"],
        )
        self.export_teams_chats_card.clicked.connect(self.export_teams_chats_requested.emit)
        grid = QGridLayout()
        grid.setSpacing(12)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.addWidget(self.resolve_upns_card, 0, 0)
        grid.addWidget(self.resolve_devices_card, 0, 1)
        grid.addWidget(self.compare_groups_card, 1, 0)
        grid.addWidget(self.compare_roles_card, 1, 1)
        grid.addWidget(self.revoke_tap_card, 2, 1)
        grid.addWidget(self.tap_management_card, 2, 0)
        grid.addWidget(self.export_teams_chats_card, 3, 0)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.setSpacing(12)
        layout.addWidget(header)
        layout.addLayout(grid)
        layout.addStretch()


class ToolsView(QWidget):
    """Stacked Tools hub and utility pages."""

    nested_context_changed = pyqtSignal()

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
        self.tap_revoke_view = TapRevokeView()
        self.tap_management_view = TapManagementView()
        self.teams_chat_export_view = TeamsChatExportView()
        self._stack.addWidget(self._hub)
        self._stack.addWidget(self.resolve_upns_view)
        self._stack.addWidget(self.resolve_devices_view)
        self._stack.addWidget(self.compare_groups_view)
        self._stack.addWidget(self.compare_entra_roles_view)
        self._stack.addWidget(self.tap_revoke_view)
        self._stack.addWidget(self.tap_management_view)
        self._stack.addWidget(self.teams_chat_export_view)
        self._hub.resolve_upns_requested.connect(self.open_resolve_upns)
        self._hub.resolve_devices_requested.connect(self.open_resolve_devices)
        self._hub.revoke_tap_requested.connect(self.open_revoke_tap)
        self._hub.tap_management_requested.connect(self.open_tap_management)
        self._hub.export_teams_chats_requested.connect(self.open_teams_chat_export)
        self._hub.compare_groups_requested.connect(
            lambda: self._show_page(self.compare_groups_view)
        )
        self._hub.compare_entra_roles_requested.connect(self.open_compare_entra_roles)
        self.resolve_upns_view.back_requested.connect(self._leave_resolve_upns)
        self.resolve_devices_view.back_requested.connect(self._leave_resolve_devices)
        self.compare_groups_view.back_requested.connect(self._show_hub)
        self.compare_entra_roles_view.back_requested.connect(self._show_hub)
        self.tap_revoke_view.back_requested.connect(self._show_hub)
        self.tap_management_view.back_requested.connect(self._show_hub)
        self.teams_chat_export_view.back_requested.connect(self._show_hub)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._stack)

    def nested_leaf(self) -> str:
        current = self._stack.currentWidget()
        if current is self.resolve_upns_view:
            return "Resolve UPNs"
        if current is self.resolve_devices_view:
            return "Resolve Devices"
        if current is self.compare_groups_view:
            return "Compare User Groups"
        if current is self.compare_entra_roles_view:
            return "Compare Entra Roles"
        if current is self.tap_revoke_view:
            return "Revoke TAP"
        if current is self.tap_management_view:
            return "TAP Management"
        if current is self.teams_chat_export_view:
            return "Export Teams Chats"
        return ""

    def set_leave_resolve_upns_hook(self, hook: Callable[[], None] | None) -> None:
        self._leave_resolve_upns_hook = hook

    def set_leave_resolve_devices_hook(
        self,
        hook: Callable[[], None] | None,
    ) -> None:
        self._leave_resolve_devices_hook = hook

    def _show_page(self, page: QWidget) -> None:
        self._stack.setCurrentWidget(page)
        self.nested_context_changed.emit()

    def _show_hub(self) -> None:
        self._show_page(self._hub)

    def _leave_resolve_upns(self) -> None:
        if self._leave_resolve_upns_hook is not None:
            self._leave_resolve_upns_hook()
        self._show_hub()

    def _leave_resolve_devices(self) -> None:
        if self._leave_resolve_devices_hook is not None:
            self._leave_resolve_devices_hook()
        self._show_hub()

    def open_resolve_upns(self) -> None:
        self._show_page(self.resolve_upns_view)

    def open_resolve_devices(self) -> None:
        self._show_page(self.resolve_devices_view)

    def open_compare_groups(self) -> None:
        self.compare_groups_view.begin_new_operation()
        self._show_page(self.compare_groups_view)

    def open_compare_entra_roles(self) -> None:
        self._show_page(self.compare_entra_roles_view)

    def open_revoke_tap(self, *, prefill_upn: str | None = None) -> None:
        if prefill_upn:
            self.tap_revoke_view.prefill_upn(prefill_upn)
        self._show_page(self.tap_revoke_view)

    def open_tap_management(self) -> None:
        self._show_page(self.tap_management_view)

    def open_teams_chat_export(self) -> None:
        self._show_page(self.teams_chat_export_view)
