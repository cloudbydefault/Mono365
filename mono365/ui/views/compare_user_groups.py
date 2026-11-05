"""Compare direct group memberships between two live users."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mono365.actions.group_membership_copy import GroupMembershipCopyDirection
from mono365.graph.models import LiveUser
from mono365.graph.session import GraphSessionService
from mono365.tools.group_compare import (
    GroupComparisonResult,
    GroupComparisonRow,
    GroupCopyEligibility,
    GroupPresence,
    copy_status_label,
    exchange_row_executable,
    membership_presence_label,
)
from mono365.ui.group_compare_state import (
    CompareCompletedPayload,
    GroupCompareController,
    UserResolvePayload,
)
from mono365.ui.compare_group_select_delegate import (
    SELECT_COLUMN_TOOLTIP,
    SELECT_COLUMN_WIDTH_PX,
    CompareGroupSelectDelegate,
)
from mono365.ui.live_user_picker import LiveUserPicker
from mono365.ui.theme import COLORS, mix_hex
from mono365.ui.table_column_layout import (
    ColumnResizeKind,
    TableColumnSpec,
    attach_table_column_layout,
    checkbox_column,
)
from mono365.ui.widgets import PageHeader

_MEMBERSHIP_DANGER_MUTED = mix_hex(COLORS["danger"], COLORS["background"], 0.14)
_COPY_RESTRICTED_MUTED = mix_hex(COLORS["warning"], COLORS["background"], 0.16)

_GROUP_ID_ROLE = Qt.ItemDataRole.UserRole + 1
COMPARE_TABLE_MIN_HEIGHT_PX = 300


class CompareUserGroupsView(QWidget):
    back_requested = pyqtSignal()
    copy_prepare_requested = pyqtSignal(object, object)

    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller: GroupCompareController | None = None
        self._graph: GraphSessionService | None = None
        self._pending_assisted_slot = 0
        self._result: GroupComparisonResult | None = None
        self._selected_group_ids: set[str] = set()
        self._populating_table = False
        self._allows_production = False
        self._graph_copy_available = False
        self._exchange_copy_available = False
        self._graph_generation: int | None = None

        back = QPushButton("← Tools")
        back.setObjectName("SecondaryAction")
        back.clicked.connect(self.back_requested.emit)
        title = PageHeader(
            "Compare User Groups",
            "Compare direct Microsoft Graph group memberships between two live users. "
            "Groups are matched by immutable object ID (not display name). "
            "Transitive memberships are not included.",
            trailing=back,
        )

        self._user1 = LiveUserPicker("User 1")
        self._user2 = LiveUserPicker("User 2")
        self._compare_button = QPushButton("Compare direct memberships")
        self._compare_button.setObjectName("PrimaryAction")
        self._compare_button.setEnabled(False)
        self._compare_button.clicked.connect(self._start_compare)

        self._status = QLabel()
        self._status.setWordWrap(True)
        self._copy_permission_note = QLabel()
        self._copy_permission_note.setObjectName("Muted")
        self._copy_permission_note.setWordWrap(True)
        self._copy_permission_note.hide()
        self._summary = QLabel("Select two resolved users, then compare.")
        self._summary.setObjectName("Muted")

        self._filter = QComboBox()
        self._filter.addItems(["All", "Differences", "Common", "Protected"])
        self._filter.setMinimumWidth(150)
        self._filter.currentTextChanged.connect(self._apply_filter)

        self._table = QTableWidget(0, 6)
        self._table.setObjectName("CompareUserGroupsTable")
        self._table.setHorizontalHeaderLabels(
            ["Select", "Group", "Type", "User 1", "User 2", "Copy status"]
        )
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.itemChanged.connect(self._on_table_item_changed)
        self._table.setItemDelegateForColumn(0, CompareGroupSelectDelegate(self._table))
        select_header = QTableWidgetItem("Select")
        select_header.setToolTip(SELECT_COLUMN_TOOLTIP)
        self._table.setHorizontalHeaderItem(0, select_header)
        attach_table_column_layout(
            self._table,
            settings_key="views.compare_user_groups.table",
            columns=(
                checkbox_column(width=SELECT_COLUMN_WIDTH_PX),
                TableColumnSpec(default_width=200),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=72),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=88),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=88),
                TableColumnSpec(default_width=140),
            ),
        )
        self._table.setMinimumHeight(COMPARE_TABLE_MIN_HEIGHT_PX)
        table_policy = QSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        self._table.setSizePolicy(table_policy)

        self._copy_to_user1 = QPushButton("Copy selected → User 1")
        self._copy_to_user1.setEnabled(False)
        self._copy_to_user1.clicked.connect(
            lambda: self._request_copy(GroupMembershipCopyDirection.USER2_TO_USER1)
        )
        self._copy_to_user2 = QPushButton("Copy selected → User 2")
        self._copy_to_user2.setEnabled(False)
        self._copy_to_user2.clicked.connect(
            lambda: self._request_copy(GroupMembershipCopyDirection.USER1_TO_USER2)
        )
        copy_row = QHBoxLayout()
        copy_row.addWidget(self._copy_to_user1)
        copy_row.addWidget(self._copy_to_user2)
        copy_row.addStretch()

        user_row = QHBoxLayout()
        user_row.setSpacing(12)
        user_row.addWidget(self._user1, 1)
        user_row.addWidget(self._user2, 1)

        summary_filter_row = QHBoxLayout()
        summary_filter_row.addWidget(self._summary, 1)
        summary_filter_row.addStretch()
        summary_filter_row.addWidget(QLabel("Show"))
        summary_filter_row.addWidget(self._filter)

        self._legend = QLabel()
        self._legend.setObjectName("Muted")
        self._legend.setTextFormat(Qt.TextFormat.RichText)
        self._legend.setText(_membership_legend_html())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.setSpacing(8)
        layout.addWidget(title)
        layout.addLayout(user_row)
        layout.addWidget(self._compare_button)
        layout.addWidget(self._status)
        layout.addWidget(self._copy_permission_note)
        layout.addLayout(summary_filter_row)
        layout.addWidget(self._legend)
        layout.addWidget(self._table, 1)
        layout.addLayout(copy_row)

        self._user1.resolve_requested.connect(lambda t: self._resolve(1, t))
        self._user2.resolve_requested.connect(lambda t: self._resolve(2, t))
        self._user1.assisted_requested.connect(lambda t: self._request_assisted(1, t))
        self._user2.assisted_requested.connect(lambda t: self._request_assisted(2, t))
        self._user1.selection_changed.connect(self._on_user_selection_changed)
        self._user2.selection_changed.connect(self._on_user_selection_changed)

    def bind_services(
        self,
        graph: GraphSessionService,
        controller: GroupCompareController,
    ) -> None:
        self._graph = graph
        self._controller = controller
        controller.compare_completed.connect(self._compare_done)
        controller.compare_failed.connect(self._compare_failed)
        controller.user_resolve_completed.connect(self._resolve_done)
        controller.user_resolve_failed.connect(self._resolve_failed)

    def comparison_result(self) -> GroupComparisonResult | None:
        return self._result

    def set_session_copy_policy(
        self,
        *,
        allows_production: bool,
        graph_copy_available: bool,
        exchange_copy_available: bool,
        graph_generation: int,
    ) -> None:
        if self._graph_generation is not None and self._graph_generation != graph_generation:
            self.invalidate_comparison_state()
        exchange_was = self._exchange_copy_available
        self._graph_generation = graph_generation
        self._allows_production = allows_production
        self._graph_copy_available = graph_copy_available
        self._exchange_copy_available = exchange_copy_available
        if exchange_was and not exchange_copy_available:
            self._prune_exchange_selections()
        self._refresh_copy_notes()
        self._update_copy_buttons()
        if self._result is not None:
            self._apply_filter(self._filter.currentText())

    def _refresh_copy_notes(self) -> None:
        messages: list[str] = []
        if not self._graph_copy_available and self._allows_production:
            messages.append(
                "Microsoft Graph copy requires GroupMember.ReadWrite.All for Graph-copyable groups."
            )
        if self._result is not None and _has_exchange_difference_rows(self._result):
            if not self._exchange_copy_available:
                messages.append(
                    "Connect Exchange Online in Settings to copy Exchange-managed memberships."
                )
        if messages:
            self._copy_permission_note.setText(" ".join(messages))
            self._copy_permission_note.show()
        else:
            self._copy_permission_note.hide()

    def _prune_exchange_selections(self) -> None:
        if not self._result or not self._selected_group_ids:
            return
        rows_by_id = {row.group_id.casefold(): row for row in self._result.rows}
        kept: set[str] = set()
        for group_id in self._selected_group_ids:
            row = rows_by_id.get(group_id.casefold())
            if row is None:
                continue
            if row.copy_eligibility is GroupCopyEligibility.EXCHANGE_MANAGED:
                continue
            kept.add(group_id)
        self._selected_group_ids = kept

    def set_graph_connected(self, connected: bool) -> None:
        if not connected:
            self.clear_live_state()
        self._update_compare_enabled()

    def clear_live_state(self) -> None:
        self._user1.reset_for_session_change()
        self._user2.reset_for_session_change()
        self._user1.set_busy(False)
        self._user2.set_busy(False)
        self._invalidate_result(clear_status=True)

    def invalidate_comparison_state(self) -> None:
        self._invalidate_result()

    def invalidate_after_copy_execution(self) -> None:
        self._invalidate_result()
        self._status.setText(
            "Group memberships changed. Run Compare direct memberships again to refresh."
        )

    def begin_new_operation(self) -> None:
        """Clear comparison inputs and selections for a fresh copy/compare run."""
        if self._controller is not None:
            self._controller.invalidate_pending()
        self._user1.reset_for_session_change()
        self._user2.reset_for_session_change()
        self._user1.set_busy(False)
        self._user2.set_busy(False)
        self._selected_group_ids.clear()
        self._invalidate_result(clear_status=True)
        self._update_compare_enabled()

    def set_assisted_resolver(self, handler) -> None:
        self._assisted_handler = handler

    def apply_assisted_user(self, slot: int, live: LiveUser, input_token: str) -> None:
        self._invalidate_result()
        picker = self._user1 if slot == 1 else self._user2
        picker.set_resolved(live, input_token=input_token)
        self._update_compare_enabled()

    def _on_user_selection_changed(self) -> None:
        self._invalidate_result()
        self._update_compare_enabled()

    def _request_assisted(self, slot: int, token: str) -> None:
        handler = getattr(self, "_assisted_handler", None)
        if handler is not None:
            handler(slot, token)

    def _resolve(self, slot: int, token: str) -> None:
        if self._controller is None:
            return
        self._invalidate_result()
        picker = self._user1 if slot == 1 else self._user2
        picker.set_busy(True)
        self._status.setText("Resolving live user…")
        try:
            self._controller.resolve_user(slot, token)
        except ValueError as error:
            picker.set_busy(False)
            self._status.setText(str(error))

    def _resolve_done(self, payload: UserResolvePayload) -> None:
        picker = self._user1 if payload.slot == 1 else self._user2
        picker.set_busy(False)
        self._invalidate_result()
        if payload.live is None:
            picker.set_unresolved(payload.message or "Unresolved user.")
            self._status.setText(payload.message or "User could not be resolved.")
        else:
            picker.set_resolved(payload.live, input_token=payload.input_token)
            self._status.clear()
        self._update_compare_enabled()

    def _resolve_failed(self, slot: int, message: str) -> None:
        picker = self._user1 if slot == 1 else self._user2
        picker.set_busy(False)
        self._status.setText(message)

    def _start_compare(self) -> None:
        if self._controller is None:
            return
        u1 = self._user1.live_user()
        u2 = self._user2.live_user()
        if u1 is None or u2 is None:
            return
        self._invalidate_result()
        self._compare_button.setEnabled(False)
        self._user1.set_busy(True)
        self._user2.set_busy(True)
        self._status.setText("Reading direct group memberships…")
        self._table.setRowCount(0)
        try:
            self._controller.start_compare(u1, u2)
        except ValueError as error:
            self._compare_failed(str(error))

    def _compare_done(self, payload: CompareCompletedPayload) -> None:
        self._user1.set_busy(False)
        self._user2.set_busy(False)
        if not self._payload_matches_current_users(payload):
            return
        self._selected_group_ids.clear()
        self._result = payload.result
        if payload.result.incomplete_message:
            self._status.setText(f"Comparison incomplete. {payload.result.incomplete_message}")
        else:
            self._status.clear()
        self._summary.setText(
            f"Common: {payload.result.common_count} · "
            f"Only User 1: {payload.result.only_user1_count} · "
            f"Only User 2: {payload.result.only_user2_count} · "
            f"Protected / non-copyable: {payload.result.protected_count}"
        )
        if payload.result.complete and not payload.result.incomplete_message:
            differences_index = self._filter.findText("Differences")
            if differences_index >= 0:
                self._filter.blockSignals(True)
                self._filter.setCurrentIndex(differences_index)
                self._filter.blockSignals(False)
                filter_label = "Differences"
            else:
                filter_label = self._filter.currentText()
        else:
            filter_label = self._filter.currentText()
        self._apply_filter(filter_label)
        self._update_compare_enabled()

    def _compare_failed(self, message: str) -> None:
        self._user1.set_busy(False)
        self._user2.set_busy(False)
        self._status.setText(message)
        self._update_compare_enabled()

    def _both_resolved(self) -> bool:
        return self._user1.live_user() is not None and self._user2.live_user() is not None

    def _same_user(self) -> bool:
        u1 = self._user1.live_user()
        u2 = self._user2.live_user()
        if u1 is None or u2 is None:
            return False
        return u1.id.casefold() == u2.id.casefold()

    def _payload_matches_current_users(self, payload: CompareCompletedPayload) -> bool:
        session = self._graph.session if self._graph is not None else None
        if session is None:
            return False
        if session.tenant_id.casefold() != payload.tenant_id.casefold():
            return False
        u1 = self._user1.live_user()
        u2 = self._user2.live_user()
        if u1 is None or u2 is None:
            return False
        return (
            u1.id.casefold() == payload.user1_object_id.casefold()
            and u2.id.casefold() == payload.user2_object_id.casefold()
        )

    def _invalidate_result(self, *, clear_status: bool = False) -> None:
        self._result = None
        self._selected_group_ids.clear()
        self._table.setRowCount(0)
        self._summary.setText("Select two resolved users, then compare.")
        self._update_copy_buttons()
        if clear_status:
            self._status.clear()

    def _update_compare_enabled(self) -> None:
        connected = self._graph is not None and self._graph.session is not None
        self._compare_button.setEnabled(
            connected and self._both_resolved() and not self._same_user()
        )
        if self._same_user():
            self._status.setText("Select two different users to compare.")
        self._update_copy_buttons()

    def _copy_policy_kwargs(self) -> dict[str, bool]:
        return {
            "allows_production": self._allows_production,
            "graph_copy_available": self._graph_copy_available,
            "exchange_copy_available": self._exchange_copy_available,
        }

    def _copy_base_enabled(self) -> bool:
        if self._graph is None or self._graph.session is None:
            return False
        if self._result is None or not self._result.complete:
            return False
        if not self._allows_production:
            return False
        return True

    def _selected_valid_for(self, direction: GroupMembershipCopyDirection) -> bool:
        if not self._selected_group_ids or self._result is None:
            return False
        rows_by_id = {row.group_id.casefold(): row for row in self._result.rows}
        for group_id in self._selected_group_ids:
            row = rows_by_id.get(group_id.casefold())
            if row is None:
                return False
            policy = self._copy_policy_kwargs()
            if direction is GroupMembershipCopyDirection.USER1_TO_USER2:
                if not _eligible_copy_to_user2(row, **policy):
                    return False
            else:
                if not _eligible_copy_to_user1(row, **policy):
                    return False
        return True

    def _update_copy_buttons(self) -> None:
        base = self._copy_base_enabled()
        self._copy_to_user2.setEnabled(
            base and self._selected_valid_for(GroupMembershipCopyDirection.USER1_TO_USER2)
        )
        self._copy_to_user1.setEnabled(
            base and self._selected_valid_for(GroupMembershipCopyDirection.USER2_TO_USER1)
        )

    def _request_copy(self, direction: GroupMembershipCopyDirection) -> None:
        if not self._copy_base_enabled():
            return
        if not self._selected_valid_for(direction):
            return
        self.copy_prepare_requested.emit(direction, frozenset(self._selected_group_ids))

    def _on_table_item_changed(self, item: QTableWidgetItem) -> None:
        if self._populating_table or item.column() != 0:
            return
        group_id = item.data(_GROUP_ID_ROLE)
        if not isinstance(group_id, str):
            return
        if item.checkState() is Qt.CheckState.Checked:
            self._selected_group_ids.add(group_id)
        else:
            self._selected_group_ids.discard(group_id)
        self._update_copy_buttons()

    def _apply_filter(self, label: str) -> None:
        if self._result is None:
            self._table.setRowCount(0)
            return
        rows = self._result.rows
        if label == "Differences":
            rows = tuple(r for r in rows if r.is_difference)
        elif label == "Common":
            rows = tuple(r for r in rows if r.is_common)
        elif label == "Protected":
            rows = tuple(r for r in rows if _row_is_protected(r))
        self._populate_table(rows)

    def _populate_table(self, rows: tuple[GroupComparisonRow, ...]) -> None:
        self._populating_table = True
        self._table.blockSignals(True)
        self._table.setRowCount(len(rows))
        visible_ids = {row.group_id.casefold() for row in rows}
        self._selected_group_ids = {
            gid for gid in self._selected_group_ids if gid.casefold() in visible_ids
        }
        policy = self._copy_policy_kwargs()
        confirmed = self._result is not None and self._result.complete
        for index, row in enumerate(rows):
            selectable = _row_selectable(row, **policy)
            select_item = QTableWidgetItem()
            select_item.setData(_GROUP_ID_ROLE, row.group_id)
            if selectable:
                select_item.setFlags(
                    Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable
                )
                state = (
                    Qt.CheckState.Checked
                    if row.group_id in self._selected_group_ids
                    else Qt.CheckState.Unchecked
                )
                select_item.setCheckState(state)
                select_item.setToolTip(SELECT_COLUMN_TOOLTIP)
                select_item.setTextAlignment(
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter
                )
            else:
                select_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                select_item.setText("—")
                select_item.setTextAlignment(
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter
                )
                select_item.setForeground(QColor(COLORS["muted"]))
            self._table.setItem(index, 0, select_item)
            self._table.setItem(index, 1, QTableWidgetItem(row.display_name))
            self._table.setItem(index, 2, QTableWidgetItem(row.status_label))
            self._table.setItem(
                index,
                3,
                membership_presence_table_item(row.in_user1, confirmed=confirmed),
            )
            self._table.setItem(
                index,
                4,
                membership_presence_table_item(row.in_user2, confirmed=confirmed),
            )
            copy_item = QTableWidgetItem(
                _copy_column_text(
                    row,
                    exchange_connected=self._exchange_copy_available,
                )
            )
            _style_copy_status_item(copy_item, row)
            self._table.setItem(index, 5, copy_item)
        self._table.blockSignals(False)
        self._populating_table = False
        self._update_copy_buttons()


def _membership_legend_html() -> str:
    return (
        f'<span style="color:{COLORS["teal"]};">✓ Member</span>'
        f' · <span style="color:{COLORS["danger"]};">− Missing</span>'
        f' · <span style="color:{COLORS["warning"]};">Restricted</span>'
        " copy status (protected / privileged / non-copyable)"
    )


def membership_presence_table_item(
    presence: GroupPresence,
    *,
    confirmed: bool,
) -> QTableWidgetItem:
    label = membership_presence_label(presence)
    if presence is GroupPresence.MEMBER:
        item = QTableWidgetItem(f"✓ {label}")
        item.setForeground(QColor(COLORS["teal"]))
        item.setBackground(QColor(COLORS["teal_muted"]))
        item.setToolTip("Direct member for this user.")
    elif confirmed:
        item = QTableWidgetItem(f"− {label}")
        item.setForeground(QColor(COLORS["danger"]))
        item.setBackground(QColor(_MEMBERSHIP_DANGER_MUTED))
        item.setToolTip("Not a direct member for this user.")
    else:
        item = QTableWidgetItem(label)
        item.setForeground(QColor(COLORS["muted"]))
        item.setToolTip(
            "Comparison incomplete; a Missing label may not reflect a verified absence."
        )
    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    return item


def _style_copy_status_item(item: QTableWidgetItem, row: GroupComparisonRow) -> None:
    if not _row_is_protected(row):
        return
    item.setForeground(QColor(COLORS["warning"]))
    item.setBackground(QColor(_COPY_RESTRICTED_MUTED))
    tip = row.protection_reason or "Restricted or non-copyable for membership copy."
    if item.toolTip():
        item.setToolTip(f"{item.toolTip()} · {tip}")
    else:
        item.setToolTip(tip)


def _has_exchange_difference_rows(result: GroupComparisonResult) -> bool:
    return any(
        row.is_difference
        and row.copy_eligibility is GroupCopyEligibility.EXCHANGE_MANAGED
        for row in result.rows
    )


def _row_is_protected(row: GroupComparisonRow) -> bool:
    return row.copy_eligibility not in {
        GroupCopyEligibility.GRAPH_COPYABLE,
        GroupCopyEligibility.EXCHANGE_MANAGED,
    }


def _eligible_copy_to_user2(
    row: GroupComparisonRow,
    *,
    allows_production: bool,
    graph_copy_available: bool,
    exchange_copy_available: bool,
) -> bool:
    if not row.is_difference:
        return False
    if row.in_user1 is not GroupPresence.MEMBER or row.in_user2 is not GroupPresence.MISSING:
        return False
    return _row_executable(
        row,
        row.copy_to_user2_eligibility,
        allows_production=allows_production,
        graph_copy_available=graph_copy_available,
        exchange_copy_available=exchange_copy_available,
    )


def _eligible_copy_to_user1(
    row: GroupComparisonRow,
    *,
    allows_production: bool,
    graph_copy_available: bool,
    exchange_copy_available: bool,
) -> bool:
    if not row.is_difference:
        return False
    if row.in_user2 is not GroupPresence.MEMBER or row.in_user1 is not GroupPresence.MISSING:
        return False
    return _row_executable(
        row,
        row.copy_to_user1_eligibility,
        allows_production=allows_production,
        graph_copy_available=graph_copy_available,
        exchange_copy_available=exchange_copy_available,
    )


def _row_executable(
    row: GroupComparisonRow,
    eligibility: GroupCopyEligibility | None,
    *,
    allows_production: bool,
    graph_copy_available: bool,
    exchange_copy_available: bool,
) -> bool:
    if not allows_production or eligibility is None:
        return False
    if eligibility is GroupCopyEligibility.GRAPH_COPYABLE:
        return graph_copy_available
    if eligibility is GroupCopyEligibility.EXCHANGE_MANAGED:
        return exchange_copy_available and exchange_row_executable(row)
    return False


def _row_selectable(
    row: GroupComparisonRow,
    *,
    allows_production: bool,
    graph_copy_available: bool,
    exchange_copy_available: bool,
) -> bool:
    return (
        _eligible_copy_to_user1(
            row,
            allows_production=allows_production,
            graph_copy_available=graph_copy_available,
            exchange_copy_available=exchange_copy_available,
        )
        or _eligible_copy_to_user2(
            row,
            allows_production=allows_production,
            graph_copy_available=graph_copy_available,
            exchange_copy_available=exchange_copy_available,
        )
    )


def _copy_column_text(
    row: GroupComparisonRow,
    *,
    exchange_connected: bool,
) -> str:
    if row.is_common:
        return "—"
    parts: list[str] = []
    if row.in_user1 is GroupPresence.MISSING and row.copy_to_user1_eligibility:
        parts.append(
            f"← User 1 · {copy_status_label(row.copy_to_user1_eligibility, exchange_connected=exchange_connected, direction_user_label='User 1')}"
        )
    if row.in_user2 is GroupPresence.MISSING and row.copy_to_user2_eligibility:
        parts.append(
            f"→ User 2 · {copy_status_label(row.copy_to_user2_eligibility, exchange_connected=exchange_connected, direction_user_label='User 2')}"
        )
    return " · ".join(parts) if parts else "—"
