"""Reusable bulk user resolution and selection for action workflows."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QGuiApplication
from PyQt6.QtWidgets import (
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

from mono365.targets.models import TargetIdentity, TargetType, UserIdentityHints
from mono365.tools.upn_bulk_suggestions import (
    default_selected_suggestion_ids,
    row_display_status,
    row_is_suggestion_selectable,
    suggestions_by_row_id,
    summary_counts,
)
from mono365.tools.upn_resolver import (
    UpnResolutionBatch,
    UpnResolutionRow,
    UpnResolutionStatus,
    account_label,
    default_selected_row_ids,
    row_is_copyable,
)
from mono365.ui.compare_group_select_delegate import (
    SELECT_COLUMN_TOOLTIP,
    SELECT_COLUMN_WIDTH_PX,
    CompareGroupSelectDelegate,
)
from mono365.ui.table_column_layout import (
    ColumnResizeKind,
    TableColumnSpec,
    attach_table_column_layout,
    checkbox_column,
)
from mono365.ui.theme import COLORS
from mono365.ui.upn_assisted_review import UpnAssistedReviewDialog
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
_SOURCE_FAMILY = "access.manage_group_memberships"
_TABLE_MAX_HEIGHT = 200
_TABLE_EXPANDED_MIN_HEIGHT = 280


def target_identity_from_row(row: UpnResolutionRow) -> TargetIdentity:
    if row.object_id is None:
        raise ValueError("Resolved row has no object ID")
    return TargetIdentity(
        target_type=TargetType.USER,
        stable_identifier=row.object_id,
        display_label=row.display_name or row.original_input,
        primary_identifier=row.user_principal_name or row.original_input,
        source_family=_SOURCE_FAMILY,
        source_snapshot=Path("/"),
        captured_at=datetime.now(timezone.utc),
        user_hints=UserIdentityHints(
            object_id=row.object_id,
            upn=row.user_principal_name,
            mail=row.mail,
            display_name=row.display_name,
            account_enabled=row.account_enabled,
            user_type=row.user_type,
        ),
    )


class BulkUserSelectorWidget(QWidget):
    """Paste, resolve, suggest, and select live Graph users for an action."""

    selection_changed = pyqtSignal()
    cleared = pyqtSignal()

    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller: UpnResolverController | None = None
        self._batch: UpnResolutionBatch | None = None
        self._suggestion_batch = None
        self._selected_row_ids: set[str] = set()
        self._selected_suggestion_row_ids: set[str] = set()
        self._duplicate_anchor_row: dict[str, int] = {}
        self._duplicate_row_ids: set[str] = set()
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
        self._table_expanded = False
        self._table_layout_stretch = 0

        self._input = QPlainTextEdit()
        self._input.setPlaceholderText(
            "Adele Vance\nLee Gu\njohn.smith@company.com"
        )
        self._input.setMaximumHeight(100)

        self._paste = QPushButton("Paste clipboard")
        self._paste.clicked.connect(self._paste_clipboard)
        self._resolve = QPushButton("Resolve users")
        self._resolve.setObjectName("PrimaryAction")
        self._resolve.clicked.connect(self._start_resolve)
        self._clear = QPushButton("Clear")
        self._clear.clicked.connect(self.clear_all)
        buttons = QHBoxLayout()
        buttons.addWidget(self._paste)
        buttons.addWidget(self._resolve)
        buttons.addWidget(self._clear)
        buttons.addStretch()

        self._status = QLabel("")
        self._status.setWordWrap(True)
        self._summary = QLabel("Paste users above, then resolve.")
        self._summary.setObjectName("Muted")

        self._apply_suggestions = QPushButton("Apply selected suggestions")
        self._apply_suggestions.clicked.connect(self._start_bulk_apply)
        self._review = QPushButton("Review unresolved…")
        self._review.clicked.connect(self._open_assisted_review)
        bulk_row = QHBoxLayout()
        bulk_row.addWidget(self._apply_suggestions)
        bulk_row.addWidget(self._review)
        bulk_row.addStretch()

        self._table = QTableWidget(0, 6)
        self._table.setHorizontalHeaderLabels(
            ["Use", "Input", "User", "UPN", "Status", "Account"]
        )
        self._table.setMaximumHeight(_TABLE_MAX_HEIGHT)
        self._table.setItemDelegateForColumn(0, CompareGroupSelectDelegate(self._table))
        self._table.itemChanged.connect(self._on_table_item_changed)
        attach_table_column_layout(
            self._table,
            settings_key="widgets.bulk_user_selector.table",
            columns=(
                checkbox_column(width=SELECT_COLUMN_WIDTH_PX),
                TableColumnSpec(default_width=160),
                TableColumnSpec(default_width=140),
                TableColumnSpec(default_width=180),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=88),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=100),
            ),
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._input)
        layout.addLayout(buttons)
        layout.addWidget(self._status)
        layout.addWidget(self._summary)
        self._layout = layout
        layout.addWidget(self._table, self._table_layout_stretch)
        layout.addLayout(bulk_row)
        self._update_action_states()

    def set_table_expanded(self, expanded: bool) -> None:
        """Give the results table more vertical space (Users workflow page)."""
        if expanded == self._table_expanded:
            return
        self._table_expanded = expanded
        if expanded:
            self._table.setMaximumHeight(16777215)
            self._table.setMinimumHeight(_TABLE_EXPANDED_MIN_HEIGHT)
            policy = QSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Expanding,
            )
            self._table.setSizePolicy(policy)
            self._table_layout_stretch = 1
        else:
            self._table.setMaximumHeight(_TABLE_MAX_HEIGHT)
            self._table.setMinimumHeight(0)
            policy = QSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Preferred,
            )
            self._table.setSizePolicy(policy)
            self._table_layout_stretch = 0
        self._layout.removeWidget(self._table)
        self._layout.insertWidget(4, self._table, self._table_layout_stretch)

    def bind_controller(self, controller: UpnResolverController) -> None:
        self._controller = controller
        controller.resolve_completed.connect(self._resolve_done)
        controller.resolve_failed.connect(self._resolve_failed)
        controller.bulk_suggestion_progress.connect(self._bulk_suggestion_progress)
        controller.bulk_suggestion_completed.connect(self._bulk_suggestion_done)
        controller.bulk_suggestion_failed.connect(self._bulk_suggestion_failed)
        controller.bulk_apply_progress.connect(self._bulk_apply_progress)
        controller.bulk_apply_completed.connect(self._bulk_apply_done)
        controller.bulk_apply_failed.connect(self._bulk_apply_failed)
        controller.assisted_search_completed.connect(self._assisted_search_done)
        controller.assisted_search_failed.connect(self._assisted_search_failed)
        controller.assisted_apply_completed.connect(self._assisted_apply_done)
        controller.assisted_apply_failed.connect(self._assisted_search_failed)

    def focus_input(self) -> None:
        self._input.setFocus()

    def invalidate_pending(self) -> None:
        if self._controller is not None:
            self._controller.invalidate_pending()
        self._bulk_suggestion_busy = False
        self._bulk_apply_busy = False
        self._suggestion_batch = None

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
            self._invalidate_session_state(
                "Graph session changed. Resolve users again."
            )
        self._update_action_states()

    def clear_all(self) -> None:
        self.invalidate_pending()
        self._input.clear()
        self._batch = None
        self._batch_stale = False
        self._selected_row_ids.clear()
        self._selected_suggestion_row_ids.clear()
        self._duplicate_anchor_row.clear()
        self._duplicate_row_ids.clear()
        self._table.setRowCount(0)
        self._summary.setText("Paste users above, then resolve.")
        self._status.clear()
        self._update_action_states()
        self.selection_changed.emit()
        self.cleared.emit()

    def has_confirmed_selected_users(self) -> bool:
        return self.selected_action_user_count() > 0

    def selected_action_user_count(self) -> int:
        return len(self._selected_action_rows())

    def unresolved_input_count(self) -> int:
        if self._batch is None:
            return 0
        suggestions = suggestions_by_row_id(self._suggestion_batch)
        counts = summary_counts(
            self._batch.rows,
            suggestions,
            selected_output_count=0,
        )
        return counts["unresolved"] + counts["suggested"]

    def build_target_identities(self) -> tuple[TargetIdentity, ...]:
        identities: list[TargetIdentity] = []
        seen: set[str] = set()
        for row in self._selected_action_rows():
            key = row.object_id.casefold()
            if key in seen:
                continue
            seen.add(key)
            identities.append(target_identity_from_row(row))
        return tuple(identities)

    def _selected_action_rows(self) -> tuple[UpnResolutionRow, ...]:
        if self._batch is None or self._batch_stale:
            return ()
        rows: list[UpnResolutionRow] = []
        for row in self._batch.rows:
            if row.row_id not in self._selected_row_ids:
                continue
            if row.row_id in self._duplicate_row_ids:
                continue
            if not row_is_copyable(row):
                continue
            if row.object_id is None:
                continue
            rows.append(row)
        return tuple(rows)

    def _invalidate_session_state(self, message: str) -> None:
        self.invalidate_pending()
        self._batch_stale = True
        self._status.setText(message)
        self._selected_row_ids.clear()
        self._selected_suggestion_row_ids.clear()
        self._populate_table(self._batch.rows if self._batch else ())
        self.selection_changed.emit()

    def _resolve_enabled(self) -> bool:
        return (
            self._graph_connected
            and self._users_read
            and self._controller is not None
            and not self._bulk_suggestion_busy
            and not self._bulk_apply_busy
        )

    def _has_unresolved(self) -> bool:
        return self._batch is not None and any(
            row.status is UpnResolutionStatus.UNRESOLVED for row in self._batch.rows
        )

    def _update_action_states(self) -> None:
        self._resolve.setEnabled(self._resolve_enabled())
        can_bulk = (
            self._batch is not None
            and not self._batch_stale
            and self._controller is not None
            and not self._bulk_suggestion_busy
            and not self._bulk_apply_busy
        )
        self._apply_suggestions.setEnabled(
            can_bulk and bool(self._selected_suggestion_row_ids)
        )
        self._review.setEnabled(
            can_bulk and self._has_unresolved() and not self._bulk_apply_busy
        )

    def _paste_clipboard(self) -> None:
        text = QGuiApplication.clipboard().text()
        if text:
            self._input.setPlainText(text)

    def _start_resolve(self) -> None:
        if self._controller is None or not self._resolve_enabled():
            return
        self._suggestion_batch = None
        self._selected_suggestion_row_ids.clear()
        self._status.setText("Resolving users…")
        self._controller.start_resolve(self._input.toPlainText())

    def _start_bulk_suggestions(self) -> None:
        if self._controller is None or self._batch is None or self._batch_stale:
            return
        if not self._has_unresolved():
            return
        self._bulk_suggestion_busy = True
        self._status.setText("Finding suggestions…")
        self._controller.start_bulk_assisted_search(self._batch)

    def _start_bulk_apply(self) -> None:
        if (
            self._controller is None
            or self._batch is None
            or self._suggestion_batch is None
            or self._batch_stale
        ):
            return
        self._bulk_apply_busy = True
        self._status.setText("Confirming suggestions…")
        self._controller.start_bulk_apply(
            self._batch,
            self._suggestion_batch,
            frozenset(self._selected_suggestion_row_ids),
        )

    def _resolve_done(self, payload: object) -> None:
        if not isinstance(payload, UpnResolveCompletedPayload):
            return
        self._batch = payload.batch
        self._batch_stale = False
        self._selected_row_ids = set(default_selected_row_ids(payload.batch.rows))
        self._recompute_duplicates()
        self._status.clear()
        self._update_summary()
        self._populate_table(payload.batch.rows)
        if self._has_unresolved():
            self._start_bulk_suggestions()
        self.selection_changed.emit()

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
        self._populate_table(self._batch.rows)

    def _bulk_suggestion_failed(self, payload: object) -> None:
        if not isinstance(payload, UpnBulkSuggestionFailedPayload):
            return
        if self._batch is None or payload.batch_id != self._batch.batch_id:
            return
        self._bulk_suggestion_busy = False
        self._status.setText(payload.message)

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
        self._recompute_duplicates()
        self._status.clear()
        self._update_summary()
        self._populate_table(self._batch.rows)
        self.selection_changed.emit()

    def _bulk_apply_failed(self, payload: object) -> None:
        if not isinstance(payload, UpnBulkApplyFailedPayload):
            return
        if self._batch is None or payload.batch_id != self._batch.batch_id:
            return
        self._bulk_apply_busy = False
        self._status.setText(payload.message)

    def _assisted_apply_done(self, payload: object) -> None:
        if not isinstance(payload, UpnAssistedApplyPayload):
            return
        if self._batch is None or payload.batch_id != self._batch.batch_id:
            return
        self._batch = payload.batch
        self._selected_row_ids.add(payload.row_id)
        self._recompute_duplicates()
        self._update_summary()
        self._populate_table(self._batch.rows)
        self.selection_changed.emit()

    def _recompute_duplicates(self) -> None:
        self._duplicate_anchor_row.clear()
        self._duplicate_row_ids.clear()
        if self._batch is None:
            return
        first_row_number: dict[str, int] = {}
        for index, row in enumerate(self._batch.rows, start=1):
            if not row_is_copyable(row) or row.object_id is None:
                continue
            key = row.object_id.casefold()
            if key in first_row_number:
                self._duplicate_row_ids.add(row.row_id)
                self._duplicate_anchor_row[row.row_id] = first_row_number[key]
                self._selected_row_ids.discard(row.row_id)
            else:
                first_row_number[key] = index

    def _update_summary(self) -> None:
        if self._batch is None:
            return
        suggestions = suggestions_by_row_id(self._suggestion_batch)
        counts = summary_counts(
            self._batch.rows,
            suggestions,
            selected_output_count=self.selected_action_user_count(),
        )
        self._summary.setText(
            f"Confirmed: {counts['exact'] + counts['assisted']} · "
            f"Suggested: {counts['suggested']} · "
            f"Needs review: {counts['unresolved']} · "
            f"Selected users: {counts['selected']}"
        )

    def _populate_table(self, rows: tuple[UpnResolutionRow, ...]) -> None:
        suggestions = suggestions_by_row_id(self._suggestion_batch)
        self._populating_table = True
        self._table.blockSignals(True)
        self._table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            suggestion = suggestions.get(row.row_id)
            is_duplicate = row.row_id in self._duplicate_row_ids
            copyable = (
                row_is_copyable(row)
                and not self._batch_stale
                and not is_duplicate
            )
            suggestion_selectable = (
                row_is_suggestion_selectable(row, suggestions)
                and not self._batch_stale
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
            else:
                select_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                select_item.setText("—")
                select_item.setForeground(QColor(COLORS["muted"]))
            self._table.setItem(index, 0, select_item)
            self._table.setItem(index, 1, QTableWidgetItem(row.original_input))
            display = row.display_name or "—"
            upn = row.user_principal_name or "—"
            if suggestion and suggestion.top_object_id and not suggestion.search_error:
                if row.status is UpnResolutionStatus.UNRESOLVED:
                    display = suggestion.display_name or display
                    upn = suggestion.user_principal_name or upn
            self._table.setItem(index, 2, QTableWidgetItem(display))
            self._table.setItem(index, 3, QTableWidgetItem(upn))
            status = (
                "Duplicate user"
                if is_duplicate
                else row_display_status(row, suggestion)
            )
            status_item = QTableWidgetItem(status)
            if is_duplicate:
                anchor = self._duplicate_anchor_row.get(row.row_id, 0)
                status_item.setToolTip(f"Same live user as row {anchor}")
            self._table.setItem(index, 4, status_item)
            self._table.setItem(
                index,
                5,
                QTableWidgetItem(account_label(row.account_enabled)),
            )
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
        self.selection_changed.emit()

    def _open_assisted_review(self) -> None:
        if self._batch is None or self._controller is None or self._batch_stale:
            return
        unresolved = tuple(
            row
            for row in self._batch.rows
            if row.status is UpnResolutionStatus.UNRESOLVED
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
        self._assisted_dialog.set_candidates(
            payload.row_id,
            payload.result.candidates,
        )

    def _assisted_search_failed(self, _row_id: str, message: str) -> None:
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
