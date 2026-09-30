"""Manage direct group memberships for selected user targets."""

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
from mono365.targets.models import TargetIdentity, TargetType
from mono365.tools.group_compare import GroupCopyEligibility
from mono365.ui.group_management_state import (
    GroupSearchCompletedPayload,
    GroupSearchController,
    GroupSearchPanel,
    GroupSearchRow,
)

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
            elif check.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                pass
        self._populating = False


class ManageGroupMembershipsView(QWidget):
    back_requested = pyqtSignal()
    review_prepare_requested = pyqtSignal(object, object, object)

    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller: GroupSearchController | None = None
        self._targets: tuple[TargetIdentity, ...] = ()
        self._graph_connected = False
        self._exchange_executable = False
        self._scope_status = QLabel("")
        self._scope_status.setWordWrap(True)
        self._scope_status.setObjectName("Muted")

        back = QPushButton("← Access")
        back.clicked.connect(self.back_requested.emit)
        title = QLabel("Manage Group Memberships")
        title.setObjectName("PageTitle")
        subtitle = QLabel(
            "Add or remove direct group memberships for users in the target basket. "
            "The same group cannot appear in both lists. Additions run before removals."
        )
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)

        self._target_summary = QLabel("Targets: no users selected.")
        self._target_summary.setObjectName("Muted")
        self._target_summary.setWordWrap(True)

        self._add_panel = _GroupSelectionPanel("Add groups")
        self._remove_panel = _GroupSelectionPanel("Remove groups")
        self._add_panel.selection_changed.connect(self._sync_mutual_exclusion)
        self._remove_panel.selection_changed.connect(self._sync_mutual_exclusion)

        self._review = QPushButton("Review in Action Center")
        self._review.setEnabled(False)
        self._review.clicked.connect(self._request_review)

        layout = QVBoxLayout(self)
        layout.addWidget(back, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addWidget(self._target_summary)
        layout.addWidget(self._scope_status)
        panels = QHBoxLayout()
        panels.addWidget(self._add_panel, 1)
        panels.addWidget(self._remove_panel, 1)
        layout.addLayout(panels, 1)
        layout.addWidget(self._review, alignment=Qt.AlignmentFlag.AlignRight)

    def bind_services(
        self,
        graph: GraphSessionService,
        controller: GroupSearchController,
    ) -> None:
        self._controller = controller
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
        controller.search_completed.connect(self._search_completed)
        controller.search_failed.connect(self._search_failed)
        self._update_search_enabled()

    def set_targets(self, targets: tuple[TargetIdentity, ...]) -> None:
        self._targets = targets
        users = [item for item in targets if item.target_type is TargetType.USER]
        non_users = len(targets) - len(users)
        if not targets:
            self._target_summary.setText(
                "Targets: add user targets to the basket before reviewing."
            )
        elif non_users:
            self._target_summary.setText(
                f"Users: {len(users)} · Unsupported targets: {non_users}"
            )
        else:
            self._target_summary.setText(
                f"Targets: {len(users)} user(s) selected for membership changes."
            )
        self._update_review_enabled()

    def set_graph_connected(self, connected: bool) -> None:
        self._graph_connected = connected
        self._update_search_enabled()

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
        self._update_review_enabled()

    def _update_search_enabled(self) -> None:
        enabled = self._graph_connected and self._controller is not None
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
        self._update_review_enabled()

    def _unsupported_target_count(self) -> int:
        return sum(
            1 for item in self._targets if item.target_type is not TargetType.USER
        )

    def _update_review_enabled(self) -> None:
        users = [item for item in self._targets if item.target_type is TargetType.USER]
        has_groups = bool(
            self._add_panel.selected_group_ids or self._remove_panel.selected_group_ids
        )
        unsupported = self._unsupported_target_count() > 0
        self._review.setEnabled(
            bool(users) and has_groups and self._graph_connected and not unsupported
        )

    def _request_review(self) -> None:
        if self._unsupported_target_count() > 0:
            count = self._unsupported_target_count()
            self._scope_status.setText(
                "Manage group memberships supports user targets only. "
                f"Remove {count} non-user target(s) from the Targets basket."
            )
            return
        users = tuple(item for item in self._targets if item.target_type is TargetType.USER)
        self.review_prepare_requested.emit(
            users,
            self._add_panel.selected_group_ids,
            self._remove_panel.selected_group_ids,
        )
