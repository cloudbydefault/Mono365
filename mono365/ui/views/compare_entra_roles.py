"""Compare direct Entra directory roles between two live users."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import LiveUser
from mono365.graph.session import GraphSessionService
from mono365.tools.role_compare import (
    EntraRoleComparisonResult,
    EntraRoleComparisonRow,
    EntraRoleState,
    RolePresence,
    entra_role_state_label,
    filter_comparison_rows,
    role_presence_label,
    summary_text,
)
from mono365.ui.live_user_picker import LiveUserPicker
from mono365.ui.role_compare_state import (
    EntraRoleCompareController,
    RoleCompareCompletedPayload,
    UserResolvePayload,
)
from mono365.ui.theme import COLORS

ROLE_COMPARE_TABLE_MIN_HEIGHT_PX = 300


class CompareEntraRolesView(QWidget):
    back_requested = pyqtSignal()

    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller: EntraRoleCompareController | None = None
        self._graph: GraphSessionService | None = None
        self._result: EntraRoleComparisonResult | None = None
        self._graph_connected = False
        self._active_read = False
        self._eligible_read = False
        self._graph_generation: int | None = None

        back = QPushButton("← Tools")
        back.clicked.connect(self.back_requested.emit)
        title = QLabel("Compare Entra Roles")
        title.setObjectName("PageTitle")
        subtitle = QLabel(
            "Compare current direct Active and PIM-eligible Microsoft Entra "
            "directory roles between two live users. Current direct user "
            "assignments only — indirect privilege through role-assignable "
            "groups is not included."
        )
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)

        self._user1 = LiveUserPicker("User 1")
        self._user2 = LiveUserPicker("User 2")
        self._compare_button = QPushButton("Compare roles")
        self._compare_button.setObjectName("PrimaryAction")
        self._compare_button.setEnabled(False)
        self._compare_button.clicked.connect(self._start_compare)

        self._status = QLabel()
        self._status.setWordWrap(True)
        self._capability_note = QLabel()
        self._capability_note.setObjectName("Muted")
        self._capability_note.setWordWrap(True)
        self._capability_note.hide()
        self._summary = QLabel("Select two resolved users, then compare.")
        self._summary.setObjectName("Muted")

        self._difference_filter = QComboBox()
        self._difference_filter.addItems(["All", "Differences", "Common"])
        self._difference_filter.setMinimumWidth(140)
        self._difference_filter.currentTextChanged.connect(self._apply_filters)

        self._state_filter = QComboBox()
        self._state_filter.addItems(["Active + Eligible", "Active", "Eligible"])
        self._state_filter.setMinimumWidth(150)
        self._state_filter.currentTextChanged.connect(self._apply_filters)

        self._table = QTableWidget(0, 5)
        self._table.setObjectName("CompareEntraRolesTable")
        self._table.setHorizontalHeaderLabels(
            ["Role", "State", "Scope", "User 1", "User 2"]
        )
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        header = self._table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self._table.setMinimumHeight(ROLE_COMPARE_TABLE_MIN_HEIGHT_PX)
        self._table.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )

        user_row = QHBoxLayout()
        user_row.setSpacing(12)
        user_row.addWidget(self._user1, 1)
        user_row.addWidget(self._user2, 1)

        filter_row = QHBoxLayout()
        filter_row.addWidget(self._summary, 1)
        filter_row.addStretch()
        filter_row.addWidget(QLabel("Show"))
        filter_row.addWidget(self._difference_filter)
        filter_row.addWidget(QLabel("State"))
        filter_row.addWidget(self._state_filter)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(8)
        layout.addWidget(back)
        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addLayout(user_row)
        layout.addWidget(self._compare_button)
        layout.addWidget(self._status)
        layout.addWidget(self._capability_note)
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
        controller: EntraRoleCompareController,
    ) -> None:
        self._graph = graph
        self._controller = controller
        controller.compare_completed.connect(self._compare_done)
        controller.compare_failed.connect(self._compare_failed)
        controller.user_resolve_completed.connect(self._resolve_done)
        controller.user_resolve_failed.connect(self._resolve_failed)

    def set_assisted_resolver(self, handler) -> None:
        self._assisted_handler = handler

    def apply_assisted_user(self, slot: int, live: LiveUser, input_token: str) -> None:
        self._invalidate_result()
        picker = self._user1 if slot == 1 else self._user2
        picker.set_resolved(live, input_token=input_token)
        self._update_compare_enabled()

    def set_graph_policy(
        self,
        *,
        connected: bool,
        active_read: bool,
        eligible_read: bool,
        graph_generation: int,
    ) -> None:
        if self._graph_generation is not None and self._graph_generation != graph_generation:
            self.clear_live_state()
        self._graph_connected = connected
        self._active_read = active_read
        self._eligible_read = eligible_read
        self._graph_generation = graph_generation
        self._refresh_capability_note()
        self._update_compare_enabled()

    def set_graph_connected(self, connected: bool) -> None:
        if not connected:
            self.clear_live_state()

    def clear_live_state(self) -> None:
        self._user1.reset_for_session_change()
        self._user2.reset_for_session_change()
        self._user1.set_busy(False)
        self._user2.set_busy(False)
        self._invalidate_result(clear_status=True)

    def _refresh_capability_note(self) -> None:
        if not self._graph_connected:
            self._capability_note.hide()
            return
        messages: list[str] = []
        if not self._active_read:
            messages.append(
                "Active roles unavailable. Reconnect after granting "
                "RoleManagement.Read.Directory."
            )
        if not self._eligible_read:
            messages.append(
                "PIM eligibility unavailable. Reconnect after granting "
                "RoleEligibilitySchedule.Read.Directory."
            )
        if messages:
            self._capability_note.setText(" ".join(messages))
            self._capability_note.show()
        else:
            self._capability_note.hide()

    def _request_assisted(self, slot: int, token: str) -> None:
        handler = getattr(self, "_assisted_handler", None)
        if handler is not None:
            handler(slot, token)

    def _on_user_selection_changed(self) -> None:
        self._invalidate_result()
        self._update_compare_enabled()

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
        self._status.setText("Reading directory role assignments…")
        self._table.setRowCount(0)
        try:
            self._controller.start_compare(u1, u2)
        except ValueError as error:
            self._compare_failed(str(error))

    def _compare_done(self, payload: RoleCompareCompletedPayload) -> None:
        self._user1.set_busy(False)
        self._user2.set_busy(False)
        if not self._payload_matches_current_users(payload):
            return
        self._result = payload.result
        if payload.result.status_messages:
            self._status.setText(" ".join(payload.result.status_messages))
        else:
            self._status.clear()
        self._summary.setText(summary_text(payload.result))
        self._apply_filters()
        self._update_compare_enabled()

    def _compare_failed(self, message: str) -> None:
        self._user1.set_busy(False)
        self._user2.set_busy(False)
        self._status.setText(message)
        self._update_compare_enabled()

    def _payload_matches_current_users(self, payload: RoleCompareCompletedPayload) -> bool:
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

    def _both_resolved(self) -> bool:
        return self._user1.live_user() is not None and self._user2.live_user() is not None

    def _same_user(self) -> bool:
        u1 = self._user1.live_user()
        u2 = self._user2.live_user()
        if u1 is None or u2 is None:
            return False
        return u1.id.casefold() == u2.id.casefold()

    def _update_compare_enabled(self) -> None:
        connected = self._graph_connected and self._graph is not None and self._graph.session
        self._compare_button.setEnabled(
            bool(connected) and self._both_resolved() and not self._same_user()
        )
        if self._same_user():
            self._status.setText("Select two different users to compare.")

    def _apply_filters(self, *_args) -> None:
        if self._result is None:
            self._table.setRowCount(0)
            return
        rows = filter_comparison_rows(
            self._result.rows,
            self._difference_filter.currentText(),
            self._state_filter.currentText(),
        )
        self._populate_table(rows)

    def _populate_table(self, rows: tuple[EntraRoleComparisonRow, ...]) -> None:
        self._table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            role_item = QTableWidgetItem(row.display_name)
            state_item = QTableWidgetItem(entra_role_state_label(row.state))
            if row.state is EntraRoleState.ELIGIBLE:
                state_item.setForeground(QColor(COLORS["muted"]))
            scope_item = QTableWidgetItem(row.scope_label)
            scope_item.setToolTip(row.scope_tooltip)
            user1_item = QTableWidgetItem(role_presence_label(row.user1_present))
            user2_item = QTableWidgetItem(role_presence_label(row.user2_present))
            if row.is_difference:
                if row.user1_present is RolePresence.MEMBER:
                    user1_item.setForeground(QColor(COLORS["accent"]))
                if row.user2_present is RolePresence.MEMBER:
                    user2_item.setForeground(QColor(COLORS["accent"]))
            self._table.setItem(index, 0, role_item)
            self._table.setItem(index, 1, state_item)
            self._table.setItem(index, 2, scope_item)
            self._table.setItem(index, 3, user1_item)
            self._table.setItem(index, 4, user2_item)
