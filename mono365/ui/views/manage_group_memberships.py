"""Manage direct group memberships — resolve users first, then group changes."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mono365.graph.session import GraphSessionService
from mono365.tools.group_compare import GroupCopyEligibility
from mono365.ui.bulk_user_selector import BulkUserSelectorWidget
from mono365.ui.group_management_state import (
    GroupSearchCompletedPayload,
    GroupSearchController,
    GroupSearchPanel,
    GroupSearchRow,
)
from mono365.ui.upn_resolver_state import UpnResolverController

_GROUP_ID_ROLE = Qt.ItemDataRole.UserRole + 1
_ELIGIBILITY_ROLE = Qt.ItemDataRole.UserRole + 2


class _GroupSelectionPanel(QGroupBox):
    selection_changed = pyqtSignal()

    def __init__(self, title: str, *, parent: QWidget | None = None) -> None:
        super().__init__(title, parent)
        self._selected: set[str] = set()
        self._selected_order: list[str] = []
        self._exchange_group_ids: set[str] = set()
        self._blocked: set[str] = set()
        self._populating = False

        self._query = QLineEdit()
        self._query.setPlaceholderText("Display name prefix…")
        self._search = QPushButton("Search")
        self._show_all = QPushButton("Show all")
        self._status = QLabel("Search for manageable groups.")
        self._status.setWordWrap(True)
        self._status.setObjectName("Muted")

        self._table = QTableWidget(0, 4)
        self._table.setHorizontalHeaderLabels(
            ["Select", "Group", "Type", "Manage status"]
        )
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.itemChanged.connect(self._on_item_changed)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)

        search_row = QHBoxLayout()
        search_row.addWidget(self._query, 1)
        search_row.addWidget(self._search)
        search_row.addWidget(self._show_all)

        layout = QVBoxLayout(self)
        layout.addLayout(search_row)
        layout.addWidget(self._status)
        layout.addWidget(self._table, 1)

    @property
    def search_button(self) -> QPushButton:
        return self._search

    @property
    def show_all_button(self) -> QPushButton:
        return self._show_all

    @property
    def query(self) -> str:
        return self._query.text()

    @property
    def selected_group_ids(self) -> tuple[str, ...]:
        return tuple(self._selected_order)

    def clear_selections(self) -> None:
        self._selected.clear()
        self._selected_order.clear()
        self._exchange_group_ids.clear()
        self._refresh_checks()

    def set_search_enabled(self, enabled: bool) -> None:
        self._search.setEnabled(enabled)
        self._show_all.setEnabled(enabled)
        self._query.setEnabled(enabled)

    def set_blocked_ids(self, blocked: frozenset[str]) -> None:
        self._blocked = {value.casefold() for value in blocked}
        self._refresh_checks()

    def set_loading_all(self) -> None:
        self._status.setText("Loading all groups…")

    def populate_rows(self, rows: tuple[GroupSearchRow, ...], *, complete: bool) -> None:
        self._populating = True
        self._table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            if row.executable_now:
                check = QTableWidgetItem("")
                check.setFlags(
                    Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsUserCheckable
                    | Qt.ItemFlag.ItemIsSelectable
                )
                check.setCheckState(
                    Qt.CheckState.Checked
                    if row.group_id in self._selected
                    else Qt.CheckState.Unchecked
                )
                if row.group_id.casefold() in self._blocked:
                    check.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    check.setCheckState(Qt.CheckState.Unchecked)
                self._table.setItem(row_index, 0, check)
            else:
                placeholder = QTableWidgetItem("—")
                placeholder.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                placeholder.setFlags(Qt.ItemFlag.ItemIsEnabled)
                self._table.setItem(row_index, 0, placeholder)
            name_item = QTableWidgetItem(row.display_name)
            name_item.setData(_GROUP_ID_ROLE, row.group_id)
            name_item.setData(_ELIGIBILITY_ROLE, row.eligibility)
            self._table.setItem(row_index, 1, name_item)
            self._table.setItem(row_index, 2, QTableWidgetItem(row.status_label))
            self._table.setItem(row_index, 3, QTableWidgetItem(row.classification_label))
        self._populating = False
        suffix = "" if complete else " · Results may be incomplete."
        self._status.setText(f"{len(rows)} groups returned.{suffix}")

    def clear_results(self) -> None:
        self._table.setRowCount(0)
        self._status.setText("Search for manageable groups.")

    def prune_exchange_selections(self) -> bool:
        removed = False
        for group_id in list(self._selected_order):
            if group_id.casefold() in {
                value.casefold() for value in self._exchange_group_ids
            }:
                self._remove_selection(group_id)
                removed = True
        if removed:
            self._refresh_checks()
            self.selection_changed.emit()
        return removed

    def _remove_selection(self, group_id: str) -> None:
        self._selected.discard(group_id)
        self._exchange_group_ids.discard(group_id)
        try:
            self._selected_order.remove(group_id)
        except ValueError:
            pass

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._populating or item.column() != 0:
            return
        name_item = self._table.item(item.row(), 1)
        if name_item is None:
            return
        group_id = name_item.data(_GROUP_ID_ROLE)
        if not isinstance(group_id, str):
            return
        eligibility = name_item.data(_ELIGIBILITY_ROLE)
        key = group_id.casefold()
        if item.checkState() is Qt.CheckState.Checked:
            if key in self._blocked:
                self._populating = True
                item.setCheckState(Qt.CheckState.Unchecked)
                self._populating = False
                return
            if group_id not in self._selected:
                self._selected_order.append(group_id)
            self._selected.add(group_id)
            if eligibility is GroupCopyEligibility.EXCHANGE_MANAGED:
                self._exchange_group_ids.add(group_id)
        else:
            self._remove_selection(group_id)
        self.selection_changed.emit()

    def _refresh_checks(self) -> None:
        self._populating = True
        for row in range(self._table.rowCount()):
            check = self._table.item(row, 0)
            name_item = self._table.item(row, 1)
            if check is None or name_item is None:
                continue
            group_id = name_item.data(_GROUP_ID_ROLE)
            if not isinstance(group_id, str):
                continue
            key = group_id.casefold()
            if key in self._blocked:
                if check.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                    check.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    check.setCheckState(Qt.CheckState.Unchecked)
                self._remove_selection(group_id)
        self._populating = False


class ManageGroupMembershipsView(QWidget):
    back_requested = pyqtSignal()
    review_prepare_requested = pyqtSignal(object, object, object)
    user_selection_changed = pyqtSignal()

    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller: GroupSearchController | None = None
        self._graph_connected = False
        self._users_read = False
        self._exchange_executable = False

        back = QPushButton("← Access")
        back.clicked.connect(self.back_requested.emit)
        title = QLabel("Manage Group Memberships")
        title.setObjectName("PageTitle")
        subtitle = QLabel(
            "Resolve users, then add or remove direct group memberships. "
            "The same group cannot appear in both lists. Additions run before removals."
        )
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)

        step1 = QLabel("1 · Users")
        step1.setObjectName("Muted")
        users_subtitle = QLabel(
            "Paste display names, UPNs, emails or object IDs. "
            "Mono365 resolves them against current Microsoft Graph data."
        )
        users_subtitle.setObjectName("Muted")
        users_subtitle.setWordWrap(True)
        self._user_selector = BulkUserSelectorWidget()
        self._user_selector.selection_changed.connect(self._on_user_selection_changed)
        self._user_selector.cleared.connect(self._on_users_cleared)

        step2 = QLabel("2 · Membership changes")
        step2.setObjectName("Muted")
        self._groups_hint = QLabel(
            "Resolve and select at least one user to choose membership changes."
        )
        self._groups_hint.setObjectName("Muted")
        self._groups_hint.setWordWrap(True)

        self._groups_step = QWidget()
        groups_layout = QVBoxLayout(self._groups_step)
        groups_layout.setContentsMargins(0, 0, 0, 0)
        self._add_panel = _GroupSelectionPanel("Add groups")
        self._remove_panel = _GroupSelectionPanel("Remove groups")
        self._add_panel.selection_changed.connect(self._sync_mutual_exclusion)
        self._remove_panel.selection_changed.connect(self._sync_mutual_exclusion)
        panels = QHBoxLayout()
        panels.addWidget(self._add_panel, 1)
        panels.addWidget(self._remove_panel, 1)
        groups_layout.addWidget(self._groups_hint)
        groups_layout.addLayout(panels, 1)

        step3 = QLabel("3 · Review")
        step3.setObjectName("Muted")
        self._review_summary = QLabel("")
        self._review_summary.setObjectName("Muted")
        self._scope_status = QLabel("")
        self._scope_status.setWordWrap(True)
        self._scope_status.setObjectName("Muted")
        self._review = QPushButton("Review in Action Center")
        self._review.setEnabled(False)
        self._review.clicked.connect(self._request_review)

        layout = QVBoxLayout(self)
        layout.addWidget(back, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addWidget(step1)
        layout.addWidget(users_subtitle)
        layout.addWidget(self._user_selector)
        layout.addWidget(step2)
        layout.addWidget(self._groups_step, 1)
        layout.addWidget(step3)
        layout.addWidget(self._review_summary)
        layout.addWidget(self._scope_status)
        layout.addWidget(self._review, alignment=Qt.AlignmentFlag.AlignRight)
        self._set_groups_step_enabled(False)

    def bind_services(
        self,
        graph: GraphSessionService,
        group_search: GroupSearchController,
        *,
        user_resolver: UpnResolverController,
    ) -> None:
        self._controller = group_search
        self._user_selector.bind_controller(user_resolver)
        self._add_panel.search_button.clicked.connect(
            lambda: self._start_search(GroupSearchPanel.ADD)
        )
        self._add_panel.show_all_button.clicked.connect(
            lambda: self._start_show_all(GroupSearchPanel.ADD)
        )
        self._remove_panel.search_button.clicked.connect(
            lambda: self._start_search(GroupSearchPanel.REMOVE)
        )
        self._remove_panel.show_all_button.clicked.connect(
            lambda: self._start_show_all(GroupSearchPanel.REMOVE)
        )
        group_search.search_completed.connect(self._search_completed)
        group_search.search_failed.connect(self._search_failed)
        self._update_groups_policy()

    def focus_users_input(self) -> None:
        self._user_selector.focus_input()

    def on_page_hidden(self) -> None:
        self._user_selector.invalidate_pending()
        if self._controller is not None:
            self._controller.invalidate_pending()

    def set_graph_policy(
        self,
        *,
        connected: bool,
        users_read: bool,
        graph_generation: int,
        tenant_id: str | None,
    ) -> None:
        self._graph_connected = connected
        self._users_read = users_read
        self._user_selector.set_graph_policy(
            connected=connected,
            users_read=users_read,
            graph_generation=graph_generation,
            tenant_id=tenant_id,
        )
        if not connected or not users_read:
            self._clear_group_selections()
        self._update_groups_policy()

    def set_exchange_executable(self, executable: bool) -> None:
        if self._exchange_executable and not executable:
            cleared = (
                self._add_panel.prune_exchange_selections()
                or self._remove_panel.prune_exchange_selections()
            )
            if cleared:
                self._scope_status.setText(
                    "Exchange-managed selections were cleared because "
                    "Exchange Online disconnected."
                )
                self._sync_mutual_exclusion()
        self._exchange_executable = executable
        self._update_review_state()

    def _set_groups_step_enabled(self, enabled: bool) -> None:
        self._groups_step.setEnabled(enabled)
        if not enabled:
            self._groups_hint.setText(
                "Resolve and select at least one user to choose membership changes."
            )
        else:
            self._groups_hint.setText("")

    def _clear_group_selections(self) -> None:
        self._add_panel.clear_selections()
        self._remove_panel.clear_selections()
        self._add_panel.clear_results()
        self._remove_panel.clear_results()

    def _on_user_selection_changed(self) -> None:
        has_users = self._user_selector.has_confirmed_selected_users()
        self._set_groups_step_enabled(has_users)
        self._update_groups_policy()
        self._update_review_state()
        self.user_selection_changed.emit()

    def _on_users_cleared(self) -> None:
        self._clear_group_selections()
        self._scope_status.clear()
        self._set_groups_step_enabled(False)
        self._update_review_state()

    def _update_groups_policy(self) -> None:
        enabled = (
            self._graph_connected
            and self._users_read
            and self._controller is not None
            and self._user_selector.has_confirmed_selected_users()
        )
        self._add_panel.set_search_enabled(enabled)
        self._remove_panel.set_search_enabled(enabled)

    def _start_search(self, panel: GroupSearchPanel) -> None:
        if self._controller is None:
            return
        target_panel = self._add_panel if panel is GroupSearchPanel.ADD else self._remove_panel
        try:
            self._controller.search(panel, target_panel.query)
        except ValueError as error:
            target_panel._status.setText(str(error))

    def _start_show_all(self, panel: GroupSearchPanel) -> None:
        if self._controller is None:
            return
        panel_view = (
            self._add_panel if panel is GroupSearchPanel.ADD else self._remove_panel
        )
        panel_view.set_loading_all()
        try:
            self._controller.show_all(panel)
        except ValueError as error:
            panel_view._status.setText(str(error))

    def _search_completed(self, payload: object) -> None:
        if not isinstance(payload, GroupSearchCompletedPayload):
            return
        panel = (
            self._add_panel
            if payload.panel is GroupSearchPanel.ADD
            else self._remove_panel
        )
        panel.populate_rows(payload.rows, complete=payload.complete)
        self._sync_mutual_exclusion()

    def _search_failed(self, panel: object, message: str) -> None:
        if panel is GroupSearchPanel.ADD:
            self._add_panel._status.setText(message)
        elif panel is GroupSearchPanel.REMOVE:
            self._remove_panel._status.setText(message)

    def _sync_mutual_exclusion(self) -> None:
        self._add_panel.set_blocked_ids(frozenset(self._remove_panel.selected_group_ids))
        self._remove_panel.set_blocked_ids(frozenset(self._add_panel.selected_group_ids))
        self._update_review_state()

    def _update_review_state(self) -> None:
        user_count = self._user_selector.selected_action_user_count()
        add_count = len(self._add_panel.selected_group_ids)
        remove_count = len(self._remove_panel.selected_group_ids)
        unresolved = self._user_selector.unresolved_input_count()
        parts = [f"{user_count} users", f"Add {add_count} groups", f"Remove {remove_count} groups"]
        self._review_summary.setText(" · ".join(parts))
        if unresolved:
            self._scope_status.setText(
                f"Selected users: {user_count} · Unresolved inputs excluded: {unresolved}"
            )
        has_groups = bool(add_count or remove_count)
        self._review.setEnabled(
            user_count > 0
            and has_groups
            and self._graph_connected
            and self._users_read
        )

    def _request_review(self) -> None:
        targets = self._user_selector.build_target_identities()
        if not targets:
            self._scope_status.setText("Select at least one confirmed user.")
            return
        self.review_prepare_requested.emit(
            targets,
            self._add_panel.selected_group_ids,
            self._remove_panel.selected_group_ids,
        )
