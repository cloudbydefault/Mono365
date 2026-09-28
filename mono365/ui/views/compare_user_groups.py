"""Compare direct group memberships between two live users."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mono365.graph.models import LiveUser
from mono365.graph.session import GraphSessionService
from mono365.tools.group_compare import (
    GroupComparisonResult,
    GroupComparisonRow,
    GroupCopyEligibility,
    GroupPresence,
    copy_status_label,
    membership_presence_label,
)
from mono365.ui.group_compare_state import (
    CompareCompletedPayload,
    GroupCompareController,
    UserResolvePayload,
)
from mono365.ui.live_user_picker import LiveUserPicker


class CompareUserGroupsView(QWidget):
    back_requested = pyqtSignal()

    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller: GroupCompareController | None = None
        self._graph: GraphSessionService | None = None
        self._pending_assisted_slot = 0
        self._result: GroupComparisonResult | None = None

        back = QPushButton("← Tools")
        back.clicked.connect(self.back_requested.emit)
        title = QLabel("Compare User Groups")
        title.setObjectName("PageTitle")
        subtitle = QLabel(
            "Compare direct Microsoft Graph group memberships between two live users. "
            "Groups are matched by immutable object ID (not display name). "
            "Transitive memberships are not included."
        )
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)

        self._user1 = LiveUserPicker("User 1")
        self._user2 = LiveUserPicker("User 2")
        self._compare_button = QPushButton("Compare direct memberships")
        self._compare_button.setEnabled(False)
        self._compare_button.clicked.connect(self._start_compare)

        self._status = QLabel()
        self._status.setWordWrap(True)
        self._summary = QLabel("Select two resolved users, then compare.")
        self._summary.setObjectName("Muted")

        self._filter = QComboBox()
        self._filter.addItems(["All", "Differences", "Common", "Protected"])
        self._filter.setMinimumWidth(150)
        self._filter.currentTextChanged.connect(self._apply_filter)

        self._table = QTableWidget(0, 5)
        self._table.setHorizontalHeaderLabels(
            ["Group", "Type", "User 1", "User 2", "Copy status"]
        )
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        header = self._table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 24, 32, 24)
        layout.setSpacing(10)
        layout.addWidget(back)
        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addWidget(self._user1)
        layout.addWidget(self._user2)
        layout.addWidget(self._compare_button)
        layout.addWidget(self._status)
        layout.addWidget(self._summary)
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Show"))
        filter_row.addWidget(self._filter)
        filter_row.addStretch()
        layout.addLayout(filter_row)
        layout.addWidget(self._table, 1)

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
        self._apply_filter(self._filter.currentText())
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
        self._table.setRowCount(0)
        self._summary.setText("Select two resolved users, then compare.")
        if clear_status:
            self._status.clear()

    def _update_compare_enabled(self) -> None:
        connected = self._graph is not None and self._graph.session is not None
        self._compare_button.setEnabled(
            connected and self._both_resolved() and not self._same_user()
        )
        if self._same_user():
            self._status.setText("Select two different users to compare.")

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
            rows = tuple(
                r
                for r in rows
                if _row_is_protected(r)
            )
        self._populate_table(rows)

    def _populate_table(self, rows: tuple[GroupComparisonRow, ...]) -> None:
        self._table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            self._table.setItem(index, 0, QTableWidgetItem(row.display_name))
            self._table.setItem(index, 1, QTableWidgetItem(row.status_label))
            self._table.setItem(
                index, 2, QTableWidgetItem(membership_presence_label(row.in_user1))
            )
            self._table.setItem(
                index, 3, QTableWidgetItem(membership_presence_label(row.in_user2))
            )
            self._table.setItem(index, 4, QTableWidgetItem(_copy_column_text(row)))


def _row_is_protected(row: GroupComparisonRow) -> bool:
    return row.copy_eligibility is not GroupCopyEligibility.GRAPH_COPYABLE


def _copy_column_text(row: GroupComparisonRow) -> str:
    if row.is_common:
        return "—"
    parts: list[str] = []
    if row.in_user1 is GroupPresence.MISSING and row.copy_to_user1_eligibility:
        parts.append(f"← User 1 · {copy_status_label(row.copy_to_user1_eligibility)}")
    if row.in_user2 is GroupPresence.MISSING and row.copy_to_user2_eligibility:
        parts.append(f"→ User 2 · {copy_status_label(row.copy_to_user2_eligibility)}")
    return " · ".join(parts) if parts else "—"
