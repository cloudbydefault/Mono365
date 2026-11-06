"""TAP Management dashboard — Tools operational overview."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mono365.actions.tap_management_dashboard import (
    TapDashboardTapState,
    tap_dashboard_state_label,
)
from mono365.graph.models import LiveUser
from mono365.graph.tap_methods import TapAuthenticationMethod
from mono365.teams.tap_cleanup_models import TapMessageCleanupRecord, cleanup_status_display
from mono365.teams.tap_message import format_datetime_for_display
from mono365.teams.tap_cleanup_store import TapMessageCleanupStore
from mono365.ui.assisted_user_resolution import format_assisted_user_candidate
from mono365.ui.graph_state import GraphStateController
from mono365.ui.live_user_picker import LiveUserPicker
from mono365.ui.tap_cleanup_inspect_dialog import TapCleanupRecordInspectDialog
from mono365.ui.tap_management_state import (
    TapManagementCleanupPayload,
    TapManagementController,
    TapManagementStatusPayload,
)
from mono365.ui.tap_revoke_state import (
    TapRevokeConfirmUserPayload,
    TapRevokeResolvePayload,
    TapRevokeSearchPayload,
)
from mono365.ui.table_column_layout import (
    ColumnResizeKind,
    TableColumnSpec,
    attach_table_column_layout,
)
from mono365.ui.widgets import PageHeader, StatusChip

_CANDIDATES_MAX_HEIGHT = 160

_TAP_CLEANUP_TABLE_COLUMNS: tuple[TableColumnSpec, ...] = (
    TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=88),
    TableColumnSpec(default_width=140),
    TableColumnSpec(default_width=160),
    TableColumnSpec(default_width=130),
    TableColumnSpec(default_width=130),
    TableColumnSpec(default_width=110),
)


class TapManagementView(QWidget):
    back_requested = pyqtSignal()
    open_revoke_tap_requested = pyqtSignal(str)
    open_create_tap_requested = pyqtSignal()

    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller: TapManagementController | None = None
        self._graph: GraphStateController | None = None
        self._connected = False
        self._tap_readwrite = False
        self._tenant_id: str | None = None
        self._graph_generation: int | None = None
        self._operator_object_id: str | None = None
        self._resolved_user: LiveUser | None = None
        self._tap_snapshot_state: TapDashboardTapState | None = None
        self._method: TapAuthenticationMethod | None = None
        self._search_generation = 0
        self._search_tenant_id = ""
        self._associated_records: tuple[TapMessageCleanupRecord, ...] = ()
        self._legacy_records: tuple[TapMessageCleanupRecord, ...] = ()
        self._active_cleanup_table: QTableWidget | None = None
        self._tap_status_user_id: str | None = None

        back = QPushButton("← Tools")
        back.setObjectName("SecondaryAction")
        back.clicked.connect(self.back_requested.emit)
        header = PageHeader(
            "TAP Management",
            "Operational overview for explicitly resolved users: live TAP metadata from "
            "Microsoft Graph and locally tracked Teams cleanup records for this operator. "
            "Credential values are never shown or stored.",
            trailing=back,
        )

        self._policy = QLabel()
        self._policy.setObjectName("Muted")
        self._policy.setWordWrap(True)

        summary_row = QHBoxLayout()
        summary_row.setSpacing(12)
        self._summary_tap = StatusChip("TAP: —", tone="idle", max_width=220)
        self._summary_cleanup = StatusChip("Cleanup: —", tone="idle", max_width=240)
        self._summary_scope = StatusChip("Scope: single user", tone="idle", max_width=260)
        summary_row.addWidget(self._summary_tap)
        summary_row.addWidget(self._summary_cleanup)
        summary_row.addWidget(self._summary_scope)
        summary_row.addStretch()

        self._user_picker = LiveUserPicker("Resolved user")
        self._user_picker.resolve_requested.connect(self._start_resolve)
        self._user_picker.assisted_requested.connect(self._start_search)

        self._candidates = QListWidget()
        self._candidates.setMaximumHeight(_CANDIDATES_MAX_HEIGHT)
        self._candidates.hide()
        self._candidates.itemSelectionChanged.connect(self._on_candidate_selection_changed)

        self._use_selected = QPushButton("Use selected user")
        self._use_selected.setEnabled(False)
        self._use_selected.hide()
        self._use_selected.clicked.connect(self._confirm_selected_user)

        identity_frame = QFrame()
        identity_frame.setObjectName("Panel")
        identity_form = QFormLayout(identity_frame)
        self._identity_name = QLabel("—")
        self._identity_upn = QLabel("—")
        self._identity_object_id = QLabel("—")
        for label in (self._identity_name, self._identity_upn, self._identity_object_id):
            label.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
                | Qt.TextInteractionFlag.TextSelectableByKeyboard
            )
            label.setWordWrap(True)
        identity_form.addRow("Display name:", self._identity_name)
        identity_form.addRow("UPN:", self._identity_upn)
        identity_form.addRow("Object ID:", self._identity_object_id)

        tap_frame = QFrame()
        tap_frame.setObjectName("Panel")
        tap_form = QFormLayout(tap_frame)
        self._tap_state = QLabel("—")
        self._tap_status = QLabel("—")
        self._tap_created = QLabel("—")
        self._tap_starts = QLabel("—")
        self._tap_expires = QLabel("—")
        self._tap_once = QLabel("—")
        self._tap_method_id = QLabel("—")
        self._tap_refreshed = QLabel("—")
        for label in (
            self._tap_method_id,
            self._identity_object_id,
        ):
            label.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
                | Qt.TextInteractionFlag.TextSelectableByKeyboard
            )
        tap_form.addRow("State:", self._tap_state)
        tap_form.addRow("Usability:", self._tap_status)
        tap_form.addRow("Created:", self._tap_created)
        tap_form.addRow("Valid from:", self._tap_starts)
        tap_form.addRow("Expires:", self._tap_expires)
        tap_form.addRow("One-time use:", self._tap_once)
        tap_form.addRow("Method ID:", self._tap_method_id)
        tap_form.addRow("Last refresh:", self._tap_refreshed)

        action_row = QHBoxLayout()
        self._refresh_tap = QPushButton("Refresh TAP status")
        self._refresh_tap.clicked.connect(self._refresh_tap_status)
        self._refresh_all = QPushButton("Refresh dashboard")
        self._refresh_all.clicked.connect(self._refresh_dashboard)
        self._open_revoke = QPushButton("Open Revoke TAP…")
        self._open_revoke.clicked.connect(self._open_revoke_flow)
        self._open_create = QPushButton("Create TAP…")
        self._open_create.clicked.connect(self.open_create_tap_requested.emit)
        action_row.addWidget(self._refresh_tap)
        action_row.addWidget(self._refresh_all)
        action_row.addStretch()
        action_row.addWidget(self._open_create)
        action_row.addWidget(self._open_revoke)

        self._associated_table = self._build_cleanup_table("tap_management.associated")
        self._legacy_table = self._build_cleanup_table("tap_management.legacy")
        self._associated_table.setMinimumHeight(140)
        self._legacy_table.setMinimumHeight(140)
        self._legacy_note = QLabel(
            "Legacy cleanup records have no TAP slot association. Early cleanup and "
            "user linkage are unavailable; scheduled expiration cleanup may still apply."
        )
        self._legacy_note.setObjectName("Muted")
        self._legacy_note.setWordWrap(True)

        self._inspect_cleanup = QPushButton("Inspect cleanup record…")
        self._inspect_cleanup.setEnabled(False)
        self._inspect_cleanup.clicked.connect(self._inspect_selected_cleanup)

        self._status = QLabel()
        self._status.setObjectName("Muted")
        self._status.setWordWrap(True)

        self._progress = QProgressBar()
        self._progress.setRange(0, 0)
        self._progress.hide()

        self._scroll = QScrollArea()
        self._scroll.setObjectName("TapManagementScroll")
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(24, 22, 24, 24)
        content_layout.setSpacing(12)
        content_layout.addWidget(header)
        content_layout.addWidget(self._policy)
        content_layout.addLayout(summary_row)
        content_layout.addWidget(self._user_picker)
        content_layout.addWidget(self._candidates)
        content_layout.addWidget(self._use_selected)
        content_layout.addWidget(identity_frame)
        content_layout.addWidget(QLabel("TAP metadata"))
        content_layout.addWidget(tap_frame)
        content_layout.addLayout(action_row)
        content_layout.addWidget(QLabel("Associated Teams cleanup"))
        content_layout.addWidget(self._associated_table)
        content_layout.addWidget(QLabel("Legacy cleanup (no TAP association)"))
        content_layout.addWidget(self._legacy_note)
        content_layout.addWidget(self._legacy_table)
        content_layout.addWidget(self._inspect_cleanup)
        content_layout.addWidget(self._status)
        content_layout.addWidget(self._progress)
        self._scroll.setWidget(content)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._scroll)
        self._sync_policy()
        self._sync_buttons()

    def bind_graph(
        self,
        graph: GraphStateController,
        *,
        cleanup_store: TapMessageCleanupStore | None = None,
    ) -> None:
        if self._controller is not None:
            self._controller.deleteLater()
        self._graph = graph
        self._controller = TapManagementController(
            graph.service,
            cleanup_store=cleanup_store,
        )
        self._controller.search_completed.connect(self._on_search_completed)
        self._controller.search_failed.connect(self._set_status)
        self._controller.confirm_user_completed.connect(self._on_user_confirmed)
        self._controller.confirm_user_failed.connect(self._set_status)
        self._controller.resolve_completed.connect(self._on_user_resolved)
        self._controller.resolve_failed.connect(self._set_status)
        self._controller.tap_status_completed.connect(self._on_tap_status)
        self._controller.cleanup_loaded.connect(self._on_cleanup_loaded)
        self._controller.operation_failed.connect(self._set_status)
        self._user_picker.selection_changed.connect(self._on_picker_selection_changed)
        self.set_graph_policy(
            connected=graph.service.session is not None,
            tap_readwrite=False,
            tenant_id=graph.service.session.tenant_id if graph.service.session else None,
            graph_generation=graph.service.generation,
            operator_object_id=(
                graph.service.session.operator.object_id.strip()
                if graph.service.session is not None
                and graph.service.session.operator is not None
                else None
            ),
        )

    def set_graph_policy(
        self,
        *,
        connected: bool,
        tap_readwrite: bool,
        tenant_id: str | None,
        graph_generation: int | None,
        operator_object_id: str | None,
    ) -> None:
        changed = (
            connected != self._connected
            or tap_readwrite != self._tap_readwrite
            or tenant_id != self._tenant_id
            or graph_generation != self._graph_generation
            or operator_object_id != self._operator_object_id
        )
        self._connected = connected
        self._tap_readwrite = tap_readwrite
        self._tenant_id = tenant_id
        self._graph_generation = graph_generation
        self._operator_object_id = operator_object_id
        if changed:
            self._reset_for_session_change(clear_message=False)
            self._set_status(
                "Graph session changed. Resolve a user again to refresh TAP and cleanup data."
            )
        self._sync_policy()
        self._sync_buttons()

    def _build_cleanup_table(self, settings_key: str) -> QTableWidget:
        table = QTableWidget(0, 6)
        table.setHorizontalHeaderLabels(
            [
                "Status",
                "Due",
                "User / method",
                "Chat ID",
                "Message ID",
                "Record ID",
            ]
        )
        table.verticalHeader().setVisible(False)
        attach_table_column_layout(
            table,
            settings_key=settings_key,
            columns=_TAP_CLEANUP_TABLE_COLUMNS,
        )
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.itemSelectionChanged.connect(
            lambda table=table: self._on_cleanup_table_selection_changed(table)
        )
        return table

    def _sync_policy(self) -> None:
        if not self._connected:
            self._policy.setText(
                "Connect to Microsoft Graph to resolve users and read TAP metadata."
            )
            return
        if not self._tap_readwrite:
            self._policy.setText(
                "UserAuthMethod-TAP.ReadWrite.All is required to read TAP metadata. "
                "Revoke and create flows use the same permission."
            )
            return
        tenant = self._tenant_id or "—"
        self._policy.setText(
            f"Live view for tenant {tenant}. Only users you explicitly resolve appear here."
        )

    def _sync_buttons(self) -> None:
        busy = self._controller is not None and self._controller.busy
        has_user = self._resolved_user is not None
        self._user_picker.set_busy(busy)
        self._refresh_tap.setEnabled(
            self._connected and self._tap_readwrite and has_user and not busy
        )
        self._refresh_all.setEnabled(self._connected and not busy)
        self._open_revoke.setEnabled(has_user and self._resolved_user is not None)
        self._open_create.setEnabled(self._connected)
        self._use_selected.setEnabled(
            not busy
            and self._candidates.currentItem() is not None
            and self._connected
        )
        selected = self._selected_cleanup_record()
        self._inspect_cleanup.setEnabled(selected is not None)
        if busy:
            self._progress.show()
        else:
            self._progress.hide()

    def _reset_for_session_change(self, *, clear_message: bool) -> None:
        if self._controller is not None:
            self._controller.invalidate_pending()
        self._tap_status_user_id = None
        self._resolved_user = None
        self._method = None
        self._tap_snapshot_state = None
        self._associated_records = ()
        self._legacy_records = ()
        self._active_cleanup_table = None
        self._user_picker.reset_for_session_change()
        self._candidates.clear()
        self._candidates.hide()
        self._use_selected.hide()
        self._clear_identity_and_tap_panels()
        self._clear_cleanup_tables()
        self._reset_summary_chips()
        if clear_message:
            self._status.clear()

    def _invalidate_resolved_user(self) -> None:
        if self._controller is not None:
            self._controller.invalidate_pending()
        self._tap_status_user_id = None
        self._resolved_user = None
        self._method = None
        self._tap_snapshot_state = None
        self._associated_records = ()
        self._legacy_records = ()
        self._active_cleanup_table = None
        self._candidates.clear()
        self._candidates.hide()
        self._use_selected.hide()
        self._clear_identity_and_tap_panels()
        self._clear_cleanup_tables()
        self._summary_tap.setText("TAP: —")
        self._summary_tap.set_tone("idle")
        self._summary_cleanup.setText("Cleanup: —")
        self._summary_cleanup.set_tone("idle")
        self._summary_scope.setText("Scope: single user")

    def _clear_identity_and_tap_panels(self) -> None:
        self._identity_name.setText("—")
        self._identity_upn.setText("—")
        self._identity_object_id.setText("—")
        self._clear_tap_form()

    def _clear_cleanup_tables(self) -> None:
        self._associated_table.blockSignals(True)
        self._legacy_table.blockSignals(True)
        self._associated_table.clearSelection()
        self._legacy_table.clearSelection()
        self._associated_table.blockSignals(False)
        self._legacy_table.blockSignals(False)
        self._populate_table(self._associated_table, ())
        self._populate_table(self._legacy_table, ())

    def _reset_summary_chips(self) -> None:
        self._summary_tap.setText("TAP: —")
        self._summary_tap.set_tone("idle")
        self._summary_cleanup.setText("Cleanup: —")
        self._summary_cleanup.set_tone("idle")
        self._summary_scope.setText("Scope: single user")

    def _clear_resolved_state(self, *, clear_message: bool) -> None:
        """Backward-compatible alias for session reset."""
        self._reset_for_session_change(clear_message=clear_message)

    def _clear_tap_form(self) -> None:
        for label in (
            self._tap_state,
            self._tap_status,
            self._tap_created,
            self._tap_starts,
            self._tap_expires,
            self._tap_once,
            self._tap_method_id,
            self._tap_refreshed,
        ):
            label.setText("—")

    def _set_status(self, message: str) -> None:
        self._status.setText(message)
        self._sync_buttons()

    def _start_search(self, text: str) -> None:
        if self._controller is None:
            return
        try:
            self._controller.search_live_users(text)
        except ValueError as error:
            self._set_status(str(error))
            return
        self._set_status("Searching live users…")
        self._sync_buttons()

    def _start_resolve(self, text: str) -> None:
        if self._controller is None:
            return
        try:
            self._controller.resolve_user(text)
        except ValueError as error:
            self._set_status(str(error))
            return
        self._set_status("Verifying user identity…")
        self._sync_buttons()

    def _on_search_completed(self, payload: TapRevokeSearchPayload) -> None:
        if payload.search_text.strip().casefold() != self._user_picker.input_text().strip().casefold():
            return
        self._search_generation = payload.graph_generation
        self._search_tenant_id = payload.tenant_id
        self._candidates.clear()
        candidates = payload.result.candidates
        if not candidates:
            self._set_status(
                "No matching users were found. Refine the search or resolve an exact UPN."
            )
            self._candidates.hide()
            self._use_selected.hide()
            return
        for candidate in candidates:
            item = QListWidgetItem(format_assisted_user_candidate(candidate))
            item.setData(Qt.ItemDataRole.UserRole, candidate.object_id)
            self._candidates.addItem(item)
        self._candidates.show()
        self._use_selected.show()
        self._set_status(
            f"{len(candidates)} possible match(es). Select a user, then choose Use selected user."
        )
        self._sync_buttons()

    def _on_candidate_selection_changed(self) -> None:
        self._sync_buttons()

    def _confirm_selected_user(self) -> None:
        item = self._candidates.currentItem()
        if item is None or self._controller is None:
            return
        object_id = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(object_id, str):
            return
        try:
            self._controller.confirm_selected_user(
                object_id,
                input_token=self._user_picker.input_text(),
                search_generation=self._search_generation,
                search_tenant_id=self._search_tenant_id,
            )
        except ValueError as error:
            self._set_status(str(error))
            return
        self._set_status("Confirming selected user…")
        self._sync_buttons()

    def _on_user_confirmed(self, payload: TapRevokeConfirmUserPayload) -> None:
        if payload.live is None:
            self._set_status(payload.message or "Could not confirm the selected user.")
            return
        self._apply_resolved_user(payload.live, input_token=payload.input_token)
        self._candidates.hide()
        self._use_selected.hide()
        self._set_status("User verified. Refresh TAP status to load metadata.")
        self._refresh_dashboard()

    def _on_user_resolved(self, payload: TapRevokeResolvePayload) -> None:
        assert payload.live is not None
        self._apply_resolved_user(payload.live, input_token=payload.input_token)
        self._set_status("User verified. Refresh TAP status to load metadata.")
        self._refresh_dashboard()

    def _apply_resolved_user(self, user: LiveUser, *, input_token: str) -> None:
        self._resolved_user = user
        self._user_picker.set_resolved(user, input_token=input_token)
        self._identity_name.setText(user.display_name or "—")
        self._identity_upn.setText(user.user_principal_name or "—")
        self._identity_object_id.setText(user.id)
        self._clear_tap_form()
        self._method = None
        self._tap_snapshot_state = None
        self._summary_scope.setText(f"Scope: {user.display_name or user.user_principal_name or 'user'}")
        self._sync_buttons()

    def _on_picker_selection_changed(self) -> None:
        if self._user_picker.live_user() is None and self._resolved_user is not None:
            self._invalidate_resolved_user()

    def _refresh_tap_status(self) -> None:
        if self._controller is None or self._resolved_user is None:
            return
        try:
            self._tap_status_user_id = self._resolved_user.id
            self._controller.refresh_tap_status(self._resolved_user)
        except ValueError as error:
            self._set_status(str(error))
            return
        self._set_status("Refreshing TAP metadata from Microsoft Graph…")
        self._sync_buttons()

    def _refresh_dashboard(self) -> None:
        if self._controller is None:
            return
        user_id = self._resolved_user.id if self._resolved_user is not None else None
        if self._resolved_user is not None:
            self._refresh_tap_status()
        self._controller.refresh_cleanup_records(selected_user_object_id=user_id)
        self._sync_buttons()

    def _on_tap_status(self, payload: TapManagementStatusPayload) -> None:
        if payload.session_generation != self._graph_generation:
            return
        if self._resolved_user is None:
            return
        if payload.user.id.casefold() != self._resolved_user.id.casefold():
            return
        if self._tap_status_user_id is None or (
            payload.user.id.casefold() != self._tap_status_user_id.casefold()
        ):
            return
        self._tap_snapshot_state = payload.snapshot.state
        self._method = payload.snapshot.method
        state_label = tap_dashboard_state_label(payload.snapshot.state)
        self._tap_state.setText(state_label)
        self._summary_tap.setText(f"TAP: {state_label}")
        tone = "idle"
        if payload.snapshot.state is TapDashboardTapState.LOADED:
            tone = "ok"
        elif payload.snapshot.state is TapDashboardTapState.NO_TAP:
            tone = "idle"
        elif payload.snapshot.state in {
            TapDashboardTapState.PERMISSION_DENIED,
            TapDashboardTapState.NETWORK_ERROR,
            TapDashboardTapState.UNKNOWN,
            TapDashboardTapState.READ_ERROR,
        }:
            tone = "bad"
        elif payload.snapshot.state is TapDashboardTapState.BLOCKED:
            tone = "warn"
        self._summary_tap.set_tone(tone)
        refreshed = payload.snapshot.refreshed_at.astimezone().strftime("%Y-%m-%d %H:%M %Z")
        self._tap_refreshed.setText(refreshed)
        method = payload.snapshot.method
        if method is None:
            self._tap_status.setText(payload.snapshot.message or "—")
            self._tap_created.setText("—")
            self._tap_starts.setText("—")
            self._tap_expires.setText("—")
            self._tap_once.setText("—")
            self._tap_method_id.setText("—")
        else:
            self._tap_status.setText(method.status_label(now=payload.snapshot.refreshed_at))
            self._tap_created.setText(format_datetime_for_display(method.created_at))
            self._tap_starts.setText(format_datetime_for_display(method.starts_at))
            self._tap_expires.setText(format_datetime_for_display(method.expires_at))
            once = method.is_usable_once
            self._tap_once.setText(
                "Yes" if once is True else "No" if once is False else "—"
            )
            self._tap_method_id.setText(method.method_id)
        if payload.snapshot.message and method is None:
            self._set_status(payload.snapshot.message)
        else:
            self._set_status("TAP metadata refreshed.")
        self._sync_buttons()

    def _on_cleanup_loaded(self, payload: TapManagementCleanupPayload) -> None:
        if payload.session_generation != self._graph_generation:
            return
        selected = self._selected_cleanup_record()
        previous_id = selected.record_id if selected is not None else None
        self._associated_records = payload.associated
        self._legacy_records = payload.legacy
        self._clear_cleanup_table_selection()
        self._populate_table(self._associated_table, payload.associated)
        self._populate_table(self._legacy_table, payload.legacy)
        if previous_id is not None:
            self._restore_cleanup_selection(record_id=previous_id)
        total = len(payload.associated) + len(payload.legacy)
        self._summary_cleanup.setText(f"Cleanup: {total} record(s)")
        self._summary_cleanup.set_tone("ok" if total else "idle")
        self._sync_buttons()

    def _on_cleanup_table_selection_changed(self, table: QTableWidget) -> None:
        row = table.currentRow()
        if row < 0 or not self._cleanup_table_row_selected(table, row):
            if self._active_cleanup_table is table:
                self._active_cleanup_table = None
            self._sync_buttons()
            return
        other = (
            self._legacy_table
            if table is self._associated_table
            else self._associated_table
        )
        other.blockSignals(True)
        other.clearSelection()
        other.setCurrentCell(-1, -1)
        other.blockSignals(False)
        self._active_cleanup_table = table
        self._sync_buttons()

    def _clear_cleanup_table_selection(self) -> None:
        self._active_cleanup_table = None
        self._associated_table.blockSignals(True)
        self._legacy_table.blockSignals(True)
        self._associated_table.clearSelection()
        self._legacy_table.clearSelection()
        self._associated_table.setCurrentCell(-1, -1)
        self._legacy_table.setCurrentCell(-1, -1)
        self._associated_table.blockSignals(False)
        self._legacy_table.blockSignals(False)

    def _restore_cleanup_selection(self, *, record_id: str) -> None:
        target = record_id.casefold()
        for table, records in (
            (self._associated_table, self._associated_records),
            (self._legacy_table, self._legacy_records),
        ):
            for row, record in enumerate(records):
                if record.record_id.casefold() != target:
                    continue
                other = (
                    self._legacy_table
                    if table is self._associated_table
                    else self._associated_table
                )
                other.blockSignals(True)
                other.clearSelection()
                other.setCurrentCell(-1, -1)
                other.blockSignals(False)
                table.blockSignals(True)
                table.selectRow(row)
                table.blockSignals(False)
                self._active_cleanup_table = table
                return

    def _populate_table(
        self,
        table: QTableWidget,
        records: tuple[TapMessageCleanupRecord, ...],
    ) -> None:
        table.setRowCount(len(records))
        for row, record in enumerate(records):
            slot_summary = "—"
            if record.tap_slots:
                parts = []
                for slot in record.tap_slots:
                    method = slot.authentication_method_id or "—"
                    parts.append(f"{slot.user_object_id}\n{method}")
                slot_summary = "\n".join(parts)
            values = (
                cleanup_status_display(record.status),
                record.cleanup_due_at.astimezone().strftime("%Y-%m-%d %H:%M %Z"),
                slot_summary,
                record.chat_id,
                record.message_id,
                record.record_id,
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setData(Qt.ItemDataRole.UserRole, record.record_id)
                table.setItem(row, column, item)

    def _cleanup_table_row_selected(self, table: QTableWidget, row: int) -> bool:
        if row < 0 or row >= table.rowCount():
            return False
        model = table.selectionModel()
        if model is None or not model.hasSelection():
            return False
        return any(index.row() == row for index in model.selectedRows())

    def _selected_cleanup_record(self) -> TapMessageCleanupRecord | None:
        table = self._active_cleanup_table
        if table is None:
            return None
        row = table.currentRow()
        if not self._cleanup_table_row_selected(table, row):
            return None
        records = (
            self._associated_records
            if table is self._associated_table
            else self._legacy_records
        )
        if row >= len(records):
            return None
        return records[row]

    def _inspect_selected_cleanup(self) -> None:
        record = self._selected_cleanup_record()
        if record is None:
            return
        dialog = TapCleanupRecordInspectDialog(record, parent=self)
        dialog.exec()

    def _open_revoke_flow(self) -> None:
        if self._resolved_user is None:
            return
        upn = self._resolved_user.user_principal_name or ""
        self.open_revoke_tap_requested.emit(upn.strip())
