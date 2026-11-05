"""Resolve UPNs — bulk live Graph UPN lookup (read-only Tools utility)."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QGuiApplication
from PyQt6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mono365.tools.upn_bulk_suggestions import (
    UpnBulkSuggestionBatch,
    default_selected_suggestion_ids,
    filter_rows_with_suggestions,
    match_strength_label,
    row_display_status,
    row_is_suggestion_selectable,
    resolve_upn_table_notes,
    suggestions_by_row_id,
    summary_counts,
)
from mono365.tools.upn_resolver import (
    UpnResolutionBatch,
    UpnResolutionRow,
    UpnResolutionStatus,
    account_label,
    default_selected_row_ids,
    format_input_upn_mapping,
    format_selected_upns,
    format_unresolved_inputs,
    row_is_copyable,
)
from mono365.ui.compare_group_select_delegate import (
    SELECT_COLUMN_TOOLTIP,
    SELECT_COLUMN_WIDTH_PX,
    CompareGroupSelectDelegate,
)
from mono365.ui.theme import COLORS
from mono365.ui.upn_assisted_review import UpnAssistedReviewDialog
from mono365.ui.table_column_layout import (
    ColumnResizeKind,
    TableColumnSpec,
    attach_table_column_layout,
    checkbox_column,
)
from mono365.ui.widgets import PageHeader
from mono365.ui.upn_resolver_state import (
    UpnAssistedApplyPayload,
    UpnAssistedSearchPayload,
    UpnBulkApplyCompletedPayload,
    UpnBulkApplyFailedPayload,
    UpnBulkSuggestionCompletedPayload,
    UpnBulkSuggestionFailedPayload,
    UpnResolverController,
    UpnResolveCompletedPayload,
)

_ROW_ID_ROLE = Qt.ItemDataRole.UserRole + 1
_USE_MODE_ROLE = Qt.ItemDataRole.UserRole + 2
_USE_MODE_COPY = "copy"
_USE_MODE_SUGGESTION = "suggestion"
RESOLVE_UPNS_TABLE_MIN_HEIGHT_PX = 300


class ResolveUpnsView(QWidget):
    back_requested = pyqtSignal()

    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller: UpnResolverController | None = None
        self._batch: UpnResolutionBatch | None = None
        self._suggestion_batch: UpnBulkSuggestionBatch | None = None
        self._selected_row_ids: set[str] = set()
        self._selected_suggestion_row_ids: set[str] = set()
        self._populating_table = False
        self._graph_connected = False
        self._users_read = False
        self._graph_generation: int | None = None
        self._batch_stale = False
        self._bulk_suggestion_busy = False
        self._bulk_apply_busy = False
        self._assisted_dialog: UpnAssistedReviewDialog | None = None
        self._assisted_search_generation = 0
        self._assisted_search_tenant_id = ""

        back = QPushButton("← Tools")
        back.setObjectName("SecondaryAction")
        back.clicked.connect(self.back_requested.emit)
        title = PageHeader(
            "Resolve UPNs",
            "Paste display names, UPNs, emails or object IDs. "
            "Resolution uses current live Microsoft Graph data.",
            trailing=back,
        )

        self._input = QPlainTextEdit()
        self._input.setPlaceholderText(
            "One user per line…\nLee Gu\nAdele Vance\njohn.smith@contoso.com"
        )
        self._input.setMaximumHeight(140)

        self._paste = QPushButton("Paste clipboard")
        self._paste.clicked.connect(self._paste_clipboard)
        self._resolve = QPushButton("Resolve users")
        self._resolve.setObjectName("PrimaryAction")
        self._resolve.clicked.connect(self._start_resolve)
        self._clear = QPushButton("Clear")
        self._clear.clicked.connect(self._clear_all)
        input_buttons = QHBoxLayout()
        input_buttons.addWidget(self._paste)
        input_buttons.addWidget(self._resolve)
        input_buttons.addWidget(self._clear)
        input_buttons.addStretch()

        self._graph_note = QLabel()
        self._graph_note.setObjectName("Muted")
        self._graph_note.setWordWrap(True)
        self._status = QLabel()
        self._status.setWordWrap(True)
        self._copy_status = QLabel()
        self._copy_status.setObjectName("Muted")

        self._summary = QLabel("Paste users above, then resolve.")
        self._summary.setObjectName("Muted")
        self._filter = QComboBox()
        self._filter.addItems(
            [
                "All",
                "Resolved",
                "Exact",
                "Assisted",
                "Suggested",
                "Needs review",
                "Errors",
            ]
        )
        self._filter.setMinimumWidth(150)
        self._filter.currentTextChanged.connect(self._apply_filter)

        self._table = QTableWidget(0, 9)
        self._table.setObjectName("ResolveUpnsTable")
        self._table.setHorizontalHeaderLabels(
            [
                "Use",
                "Input",
                "Status",
                "Display name",
                "UPN",
                "Match",
                "User type",
                "Account",
                "Notes",
            ]
        )
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.itemChanged.connect(self._on_table_item_changed)
        self._table.setItemDelegateForColumn(0, CompareGroupSelectDelegate(self._table))
        use_header = QTableWidgetItem("Use")
        use_header.setToolTip(SELECT_COLUMN_TOOLTIP)
        self._table.setHorizontalHeaderItem(0, use_header)
        attach_table_column_layout(
            self._table,
            settings_key="views.resolve_upns.table",
            columns=(
                checkbox_column(width=SELECT_COLUMN_WIDTH_PX),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=100),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=88),
                TableColumnSpec(default_width=160),
                TableColumnSpec(default_width=180),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=88),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=88),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=100),
                TableColumnSpec(default_width=140),
            ),
        )
        self._table.setMinimumHeight(RESOLVE_UPNS_TABLE_MIN_HEIGHT_PX)
        self._table.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )

        self._apply_suggestions = QPushButton("Apply selected suggestions")
        self._apply_suggestions.setObjectName("PrimaryAction")
        self._apply_suggestions.setEnabled(False)
        self._apply_suggestions.clicked.connect(self._start_bulk_apply)
        self._refresh_suggestions = QPushButton("Refresh suggestions")
        self._refresh_suggestions.setEnabled(False)
        self._refresh_suggestions.clicked.connect(self._start_bulk_suggestions)
        self._review = QPushButton("Review unresolved…")
        self._review.setEnabled(False)
        self._review.clicked.connect(self._open_review)
        self._select_exact = QPushButton("Select exact only")
        self._select_exact.clicked.connect(self._select_exact_only)
        self._select_resolved = QPushButton("Select all resolved")
        self._select_resolved.clicked.connect(self._select_all_resolved)
        self._clear_selection = QPushButton("Clear selection")
        self._clear_selection.clicked.connect(self._clear_selection_rows)
        self._copy_upns = QPushButton("Copy selected UPNs")
        self._copy_upns.clicked.connect(self._copy_selected_upns)
        self._copy_mapping = QPushButton("Copy input → UPN mapping")
        self._copy_mapping.clicked.connect(self._copy_mapping_clipboard)
        self._copy_unresolved = QPushButton("Copy unresolved inputs")
        self._copy_unresolved.clicked.connect(self._copy_unresolved_clipboard)

        bulk_row = QHBoxLayout()
        bulk_row.addWidget(self._apply_suggestions)
        bulk_row.addWidget(self._refresh_suggestions)
        bulk_row.addWidget(self._review)
        bulk_row.addStretch()

        helper_row = QHBoxLayout()
        helper_row.addWidget(self._select_exact)
        helper_row.addWidget(self._select_resolved)
        helper_row.addWidget(self._clear_selection)
        helper_row.addStretch()
        helper_row.addWidget(self._copy_upns)
        helper_row.addWidget(self._copy_mapping)
        helper_row.addWidget(self._copy_unresolved)

        summary_filter_row = QHBoxLayout()
        summary_filter_row.addWidget(self._summary, 1)
        summary_filter_row.addStretch()
        summary_filter_row.addWidget(QLabel("Show"))
        summary_filter_row.addWidget(self._filter)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.setSpacing(8)
        layout.addWidget(title)
        layout.addWidget(self._input)
        layout.addLayout(input_buttons)
        layout.addWidget(self._graph_note)
        layout.addWidget(self._status)
        layout.addLayout(summary_filter_row)
        layout.addWidget(self._table, 1)
        layout.addLayout(bulk_row)
        layout.addLayout(helper_row)
        layout.addWidget(self._copy_status)
        self._refresh_graph_note()
        self._update_action_states()

    def bind_services(self, controller: UpnResolverController) -> None:
        self._controller = controller
        controller.resolve_completed.connect(self._resolve_done)
        controller.resolve_failed.connect(self._resolve_failed)
        controller.assisted_search_completed.connect(self._assisted_search_done)
        controller.assisted_search_failed.connect(self._assisted_search_failed)
        controller.assisted_apply_completed.connect(self._assisted_apply_done)
        controller.assisted_apply_failed.connect(self._assisted_apply_failed)
        controller.bulk_suggestion_progress.connect(self._bulk_suggestion_progress)
        controller.bulk_suggestion_completed.connect(self._bulk_suggestion_done)
        controller.bulk_suggestion_failed.connect(self._bulk_suggestion_failed)
        controller.bulk_apply_progress.connect(self._bulk_apply_progress)
        controller.bulk_apply_completed.connect(self._bulk_apply_done)
        controller.bulk_apply_failed.connect(self._bulk_apply_failed)

    def invalidate_bulk_state(self) -> None:
        self._suggestion_batch = None
        self._selected_suggestion_row_ids.clear()
        self._bulk_suggestion_busy = False
        self._bulk_apply_busy = False

    def set_graph_policy(
        self,
        *,
        connected: bool,
        users_read: bool,
        graph_generation: int,
        tenant_id: str | None,
    ) -> None:
        previous_generation = self._graph_generation
        previous_tenant = self._batch.tenant_id if self._batch else None
        self._graph_connected = connected
        self._users_read = users_read
        self._graph_generation = graph_generation
        if self._batch is not None and (
            not connected
            or not users_read
            or previous_generation != graph_generation
            or (
                tenant_id
                and previous_tenant
                and tenant_id.casefold() != previous_tenant.casefold()
            )
        ):
            self._batch_stale = True
            self._status.setText(
                "Graph session changed. Resolve the list again before copying results."
            )
        self._refresh_graph_note()
        self._update_action_states()

    def _refresh_graph_note(self) -> None:
        if self._graph_connected and self._users_read:
            self._graph_note.setText("")
            self._graph_note.hide()
            return
        if not self._graph_connected:
            message = "Connect to Microsoft Graph with user read permission to resolve users."
        else:
            message = (
                "Microsoft Graph user read permission is required to resolve users."
            )
        self._graph_note.setText(message)
        self._graph_note.show()

    def _resolve_enabled(self) -> bool:
        return (
            self._graph_connected
            and self._users_read
            and self._controller is not None
            and not self._bulk_suggestion_busy
            and not self._bulk_apply_busy
        )

    def _suggestions_map(self) -> dict:
        return suggestions_by_row_id(self._suggestion_batch)

    def _has_unresolved(self) -> bool:
        return self._batch is not None and any(
            row.status is UpnResolutionStatus.UNRESOLVED for row in self._batch.rows
        )

    def _update_action_states(self) -> None:
        can_resolve = self._resolve_enabled()
        self._resolve.setEnabled(can_resolve)
        has_unresolved = self._has_unresolved()
        review_ok = (
            self._graph_connected
            and self._users_read
            and has_unresolved
            and not self._batch_stale
            and self._batch is not None
            and not self._bulk_apply_busy
        )
        self._review.setEnabled(review_ok)
        has_batch = self._batch is not None and not self._batch_stale
        selected_copyable = self._selected_copyable_count() > 0
        copy_ok = has_batch and selected_copyable and not self._bulk_apply_busy
        self._copy_upns.setEnabled(copy_ok)
        self._copy_mapping.setEnabled(copy_ok)
        self._copy_unresolved.setEnabled(
            has_batch
            and any(
                row.status in {UpnResolutionStatus.UNRESOLVED, UpnResolutionStatus.ERROR}
                for row in (self._batch.rows if self._batch else ())
            )
        )
        self._select_exact.setEnabled(has_batch)
        self._select_resolved.setEnabled(has_batch)
        self._clear_selection.setEnabled(has_batch)
        can_bulk = (
            has_batch
            and self._controller is not None
            and not self._bulk_suggestion_busy
            and not self._bulk_apply_busy
        )
        self._refresh_suggestions.setEnabled(can_bulk and has_unresolved)
        apply_ok = (
            can_bulk
            and len(self._selected_suggestion_row_ids) > 0
            and self._suggestion_batch is not None
        )
        self._apply_suggestions.setEnabled(apply_ok)

    def _selected_copyable_count(self) -> int:
        if self._batch is None:
            return 0
        count = 0
        for row in self._batch.rows:
            if row.row_id in self._selected_row_ids and row_is_copyable(row):
                count += 1
        return count

    def _paste_clipboard(self) -> None:
        text = QGuiApplication.clipboard().text()
        if text:
            self._input.setPlainText(text)

    def _clear_all(self) -> None:
        if self._controller is not None:
            self._controller.invalidate_pending()
        self.invalidate_bulk_state()
        self._input.clear()
        self._batch = None
        self._batch_stale = False
        self._selected_row_ids.clear()
        self._table.setRowCount(0)
        self._summary.setText("Paste users above, then resolve.")
        self._status.clear()
        self._copy_status.clear()
        self._update_action_states()

    def _start_resolve(self) -> None:
        if self._controller is None or not self._resolve_enabled():
            return
        self.invalidate_bulk_state()
        self._status.setText("Resolving users…")
        self._resolve.setEnabled(False)
        self._controller.start_resolve(self._input.toPlainText())

    def _start_bulk_suggestions(self) -> None:
        if self._controller is None or self._batch is None or self._batch_stale:
            return
        if not self._has_unresolved():
            return
        self._bulk_suggestion_busy = True
        self._suggestion_batch = None
        self._selected_suggestion_row_ids.clear()
        self._status.setText("Finding suggestions…")
        self._controller.start_bulk_assisted_search(self._batch)
        self._update_action_states()

    def _start_bulk_apply(self) -> None:
        if (
            self._controller is None
            or self._batch is None
            or self._suggestion_batch is None
            or self._batch_stale
        ):
            return
        try:
            self._bulk_apply_busy = True
            self._status.setText("Confirming suggestions…")
            self._controller.start_bulk_apply(
                self._batch,
                self._suggestion_batch,
                frozenset(self._selected_suggestion_row_ids),
            )
        except ValueError as error:
            self._bulk_apply_busy = False
            self._status.setText(str(error))
        self._update_action_states()

    def _resolve_done(self, payload: object) -> None:
        if not isinstance(payload, UpnResolveCompletedPayload):
            return
        self.invalidate_bulk_state()
        self._batch = payload.batch
        self._batch_stale = False
        self._selected_row_ids = set(default_selected_row_ids(payload.batch.rows))
        self._status.clear()
        self._update_summary()
        self._apply_filter(self._filter.currentText())
        self._update_action_states()
        if self._has_unresolved():
            self._start_bulk_suggestions()

    def _resolve_failed(self, message: str) -> None:
        self._status.setText(message)
        self._update_action_states()

    def _bulk_suggestion_progress(self, done: int, total: int) -> None:
        self._status.setText(f"Finding suggestions… {done} / {total}")

    def _bulk_suggestion_done(self, payload: object) -> None:
        if not isinstance(payload, UpnBulkSuggestionCompletedPayload):
            return
        if self._batch is None or payload.batch_id != self._batch.batch_id:
            return
        self._bulk_suggestion_busy = False
        self._suggestion_batch = payload.suggestion_batch
        self._selected_suggestion_row_ids = set(
            default_selected_suggestion_ids(payload.suggestion_batch)
        )
        self._status.clear()
        self._update_summary()
        self._apply_filter(self._filter.currentText())
        self._update_action_states()

    def _bulk_suggestion_failed(self, payload: object) -> None:
        if not isinstance(payload, UpnBulkSuggestionFailedPayload):
            return
        if self._batch is None or payload.batch_id != self._batch.batch_id:
            return
        self._bulk_suggestion_busy = False
        self._suggestion_batch = None
        self._selected_suggestion_row_ids.clear()
        self._status.setText(payload.message)
        self._update_summary()
        self._apply_filter(self._filter.currentText())
        self._update_action_states()

    def _bulk_apply_progress(self, done: int, total: int) -> None:
        self._status.setText(f"Confirming suggestions… {done} / {total}")

    def _bulk_apply_done(self, payload: object) -> None:
        if not isinstance(payload, UpnBulkApplyCompletedPayload):
            return
        if self._batch is None or payload.batch_id != self._batch.batch_id:
            return
        self._bulk_apply_busy = False
        self._batch = payload.batch
        for row_id in payload.applied_row_ids:
            self._selected_row_ids.add(row_id)
            self._selected_suggestion_row_ids.discard(row_id)
        if payload.failed_messages:
            failed = len(payload.failed_messages)
            self._status.setText(
                f"Applied {len(payload.applied_row_ids)} suggestion(s); "
                f"{failed} could not be confirmed."
            )
        else:
            self._status.clear()
        self._update_summary()
        self._apply_filter(self._filter.currentText())
        self._update_action_states()

    def _bulk_apply_failed(self, payload: object) -> None:
        if not isinstance(payload, UpnBulkApplyFailedPayload):
            return
        if self._batch is None or payload.batch_id != self._batch.batch_id:
            return
        self._bulk_apply_busy = False
        self._status.setText(payload.message)
        self._update_action_states()

    def _update_summary(self) -> None:
        if self._batch is None:
            return
        counts = summary_counts(
            self._batch.rows,
            self._suggestions_map(),
            selected_output_count=self._selected_copyable_count(),
        )
        self._summary.setText(
            f"Exact: {counts['exact']} · Assisted: {counts['assisted']} · "
            f"Suggested: {counts['suggested']} · Needs review: {counts['unresolved']} · "
            f"Errors: {counts['error']} · Selected: {counts['selected']}"
        )

    def _apply_filter(self, label: str) -> None:
        if self._batch is None:
            self._table.setRowCount(0)
            return
        rows = filter_rows_with_suggestions(
            self._batch.rows,
            label,
            self._suggestions_map(),
        )
        self._populate_table(rows)

    def _populate_table(self, rows: tuple[UpnResolutionRow, ...]) -> None:
        suggestions = self._suggestions_map()
        self._populating_table = True
        self._table.blockSignals(True)
        self._table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            suggestion = suggestions.get(row.row_id)
            copyable = row_is_copyable(row) and not self._batch_stale
            suggestion_selectable = (
                row_is_suggestion_selectable(row, suggestions) and not self._batch_stale
            )
            select_item = QTableWidgetItem()
            select_item.setData(_ROW_ID_ROLE, row.row_id)
            if copyable:
                select_item.setData(_USE_MODE_ROLE, _USE_MODE_COPY)
                select_item.setFlags(
                    Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable
                )
                state = (
                    Qt.CheckState.Checked
                    if row.row_id in self._selected_row_ids
                    else Qt.CheckState.Unchecked
                )
                select_item.setCheckState(state)
                select_item.setToolTip(SELECT_COLUMN_TOOLTIP)
                select_item.setTextAlignment(
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter
                )
            elif suggestion_selectable:
                select_item.setData(_USE_MODE_ROLE, _USE_MODE_SUGGESTION)
                select_item.setFlags(
                    Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable
                )
                state = (
                    Qt.CheckState.Checked
                    if row.row_id in self._selected_suggestion_row_ids
                    else Qt.CheckState.Unchecked
                )
                select_item.setCheckState(state)
                select_item.setToolTip("Select to apply this suggested match.")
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
            self._table.setItem(index, 1, QTableWidgetItem(row.original_input))
            status_item = QTableWidgetItem(
                row_display_status(row, suggestion),
            )
            self._table.setItem(index, 2, status_item)
            display_name = row.display_name
            upn = row.user_principal_name
            user_type = row.user_type
            account = row.account_enabled
            if suggestion is not None and suggestion.top_object_id and not suggestion.search_error:
                if row.status is UpnResolutionStatus.UNRESOLVED:
                    display_name = suggestion.display_name
                    upn = suggestion.user_principal_name
                    user_type = suggestion.user_type
                    account = suggestion.account_enabled
            self._table.setItem(index, 3, QTableWidgetItem(display_name or "—"))
            self._table.setItem(index, 4, QTableWidgetItem(upn or "—"))
            match_label = "—"
            if suggestion is not None and suggestion.match_strength is not None:
                match_label = match_strength_label(suggestion.match_strength)
            self._table.setItem(index, 5, QTableWidgetItem(match_label))
            self._table.setItem(index, 6, QTableWidgetItem(user_type or "—"))
            self._table.setItem(index, 7, QTableWidgetItem(account_label(account)))
            notes = resolve_upn_table_notes(row, suggestion)
            notes_item = QTableWidgetItem(notes if len(notes) < 80 else notes[:77] + "…")
            if notes:
                notes_item.setToolTip(notes if len(notes) < 500 else notes[:497] + "…")
            self._table.setItem(index, 8, notes_item)
        self._table.blockSignals(False)
        self._populating_table = False
        self._update_action_states()

    def _on_table_item_changed(self, item: QTableWidgetItem) -> None:
        if self._populating_table or item.column() != 0:
            return
        row_id = item.data(_ROW_ID_ROLE)
        if not isinstance(row_id, str):
            return
        mode = item.data(_USE_MODE_ROLE)
        if mode == _USE_MODE_SUGGESTION:
            if item.checkState() is Qt.CheckState.Checked:
                self._selected_suggestion_row_ids.add(row_id)
            else:
                self._selected_suggestion_row_ids.discard(row_id)
            self._update_action_states()
            return
        if item.checkState() is Qt.CheckState.Checked:
            self._selected_row_ids.add(row_id)
        else:
            self._selected_row_ids.discard(row_id)
        self._update_summary()
        self._update_action_states()

    def _select_exact_only(self) -> None:
        if self._batch is None or self._batch_stale:
            return
        self._selected_row_ids = {
            row.row_id
            for row in self._batch.rows
            if row.status is UpnResolutionStatus.EXACT and row_is_copyable(row)
        }
        self._apply_filter(self._filter.currentText())

    def _select_all_resolved(self) -> None:
        if self._batch is None or self._batch_stale:
            return
        self._selected_row_ids = set(default_selected_row_ids(self._batch.rows))
        self._apply_filter(self._filter.currentText())

    def _clear_selection_rows(self) -> None:
        self._selected_row_ids.clear()
        self._selected_suggestion_row_ids.clear()
        self._apply_filter(self._filter.currentText())
        self._update_summary()
        self._update_action_states()

    def _copy_selected_upns(self) -> None:
        if self._batch is None or self._batch_stale:
            return
        text = format_selected_upns(
            self._batch.rows,
            frozenset(self._selected_row_ids),
        )
        if not text:
            return
        QGuiApplication.clipboard().setText(text)
        count = len(text.splitlines())
        self._copy_status.setText(f"Copied {count} UPNs.")

    def _copy_mapping_clipboard(self) -> None:
        if self._batch is None or self._batch_stale:
            return
        text = format_input_upn_mapping(
            self._batch.rows,
            frozenset(self._selected_row_ids),
        )
        if not text:
            return
        QGuiApplication.clipboard().setText(text)
        count = len(text.splitlines())
        self._copy_status.setText(f"Copied {count} mappings.")

    def _copy_unresolved_clipboard(self) -> None:
        if self._batch is None or self._batch_stale:
            return
        text = format_unresolved_inputs(self._batch.rows)
        if not text:
            return
        QGuiApplication.clipboard().setText(text)
        count = len(text.splitlines())
        self._copy_status.setText(f"Copied {count} unresolved inputs.")

    def _open_review(self) -> None:
        if self._batch is None or self._controller is None:
            return
        unresolved = tuple(
            row for row in self._batch.rows if row.status is UpnResolutionStatus.UNRESOLVED
        )
        if not unresolved:
            return
        dialog = UpnAssistedReviewDialog(unresolved, parent=self)
        dialog.search_requested.connect(self._assisted_search)
        dialog.apply_requested.connect(self._assisted_apply)
        self._assisted_dialog = dialog
        dialog.exec()
        self._assisted_dialog = None

    def _assisted_search(self, row_id: str, original: str, search_text: str) -> None:
        if self._controller is None or self._batch is None:
            return
        self._assisted_search_generation = self._batch.graph_generation
        self._assisted_search_tenant_id = self._batch.tenant_id
        if self._assisted_dialog:
            self._assisted_dialog.set_search_busy(True)
        self._controller.start_assisted_search(
            self._batch.batch_id,
            row_id,
            original,
            search_text,
        )

    def _assisted_search_done(self, payload: object) -> None:
        if not isinstance(payload, UpnAssistedSearchPayload):
            return
        if self._batch is None or payload.batch_id != self._batch.batch_id:
            return
        if self._assisted_dialog is None:
            return
        self._assisted_dialog.set_search_busy(False)
        self._assisted_search_generation = payload.graph_generation
        self._assisted_search_tenant_id = payload.tenant_id
        self._assisted_dialog.set_candidates(
            payload.row_id,
            payload.result.candidates,
        )

    def _assisted_search_failed(self, _row_id: str, message: str) -> None:
        if self._batch is None:
            return
        if self._assisted_dialog:
            self._assisted_dialog.set_search_busy(False)
            self._assisted_dialog.set_status(message)

    def _assisted_apply(self, row_id: str, object_id: str) -> None:
        if self._controller is None or self._batch is None:
            return
        try:
            self._controller.apply_assisted_selection(
                self._batch,
                row_id,
                object_id,
                search_generation=self._assisted_search_generation,
                search_tenant_id=self._assisted_search_tenant_id,
            )
        except ValueError as error:
            if self._assisted_dialog:
                self._assisted_dialog.set_status(str(error))
            return
        if self._assisted_dialog:
            self._assisted_dialog.set_search_busy(True)

    def _assisted_apply_done(self, payload: object) -> None:
        if not isinstance(payload, UpnAssistedApplyPayload):
            return
        if self._batch is None or payload.batch_id != self._batch.batch_id:
            return
        row_ids = {row.row_id for row in self._batch.rows}
        if payload.row_id not in row_ids:
            return
        if self._assisted_dialog:
            self._assisted_dialog.set_search_busy(False)
        self._batch = payload.batch
        self._selected_row_ids.add(payload.row_id)
        self._selected_suggestion_row_ids.discard(payload.row_id)
        self._update_summary()
        self._apply_filter(self._filter.currentText())

    def _assisted_apply_failed(self, _row_id: str, message: str) -> None:
        if self._assisted_dialog:
            self._assisted_dialog.set_search_busy(False)
            self._assisted_dialog.set_status(message)
