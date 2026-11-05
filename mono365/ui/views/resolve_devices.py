"""Resolve Devices / Serials — bulk live Graph device lookup (read-only)."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QGuiApplication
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

from mono365.graph.capabilities import GraphCapability
from mono365.tools.device_resolver import (
    DeviceResolutionBatch,
    DeviceResolveStatus,
    candidate_is_selectable,
    default_selected_candidate_ids,
    flatten_batch,
    format_input_serial_mapping,
    format_selected_details_tsv,
    format_selected_serials,
    format_summary_text,
    format_unresolved_inputs,
    sources_label,
    status_display,
    summary_counts,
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
from mono365.ui.device_resolver_state import (
    DeviceResolveCompletedPayload,
    DeviceResolverController,
)
from mono365.ui.widgets import PageHeader

_CANDIDATE_ID_ROLE = Qt.ItemDataRole.UserRole + 1
_ROW_ID_ROLE = Qt.ItemDataRole.UserRole + 2
RESOLVE_DEVICES_TABLE_MIN_HEIGHT_PX = 300


class ResolveDevicesView(QWidget):
    back_requested = pyqtSignal()

    def __init__(self, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller: DeviceResolverController | None = None
        self._batch: DeviceResolutionBatch | None = None
        self._flat_rows: tuple = ()
        self._selected_candidate_ids: set[str] = set()
        self._populating_table = False
        self._graph_connected = False
        self._intune_read = False
        self._graph_generation: int | None = None
        self._batch_stale = False
        self._resolve_busy = False

        back = QPushButton("← Tools")
        back.setObjectName("SecondaryAction")
        back.clicked.connect(self.back_requested.emit)
        title = PageHeader(
            "Resolve Devices / Serials",
            "Paste serial numbers, device names, managed device names or UPNs. "
            "Resolution uses current Microsoft Graph / Intune data.",
            trailing=back,
        )

        self._input = QPlainTextEdit()
        self._input.setPlaceholderText(
            "One identifier per line…\nPF4ABC12\nLAPTOP-01\njohn@company.com"
        )
        self._input.setMaximumHeight(140)

        self._paste = QPushButton("Paste clipboard")
        self._paste.clicked.connect(self._paste_clipboard)
        self._resolve = QPushButton("Resolve devices")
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

        self._summary = QLabel("Paste device identifiers above, then resolve.")
        self._summary.setObjectName("Muted")
        self._filter = QComboBox()
        self._filter.addItems(
            [
                "All",
                "Resolved",
                "Multiple",
                "Not found",
                "Partial",
                "Conflicts",
                "Errors",
            ]
        )
        self._filter.setMinimumWidth(150)
        self._filter.currentTextChanged.connect(self._apply_filter)

        self._table = QTableWidget(0, 11)
        self._table.setObjectName("ResolveDevicesTable")
        self._table.setHorizontalHeaderLabels(
            [
                "Use",
                "Input",
                "Status",
                "Device",
                "Managed name",
                "Serial",
                "Primary user",
                "OS",
                "Compliance",
                "Last sync",
                "Sources",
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
            settings_key="views.resolve_devices.table",
            columns=(
                checkbox_column(width=SELECT_COLUMN_WIDTH_PX),
                TableColumnSpec(default_width=140),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=88),
                TableColumnSpec(default_width=160),
                TableColumnSpec(default_width=140),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=100),
                TableColumnSpec(default_width=160),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=72),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=88),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=100),
                TableColumnSpec(default_width=120),
            ),
        )
        self._table.setMinimumHeight(RESOLVE_DEVICES_TABLE_MIN_HEIGHT_PX)
        self._table.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )

        self._select_resolved = QPushButton("Select resolved singles")
        self._select_resolved.clicked.connect(self._select_resolved_singles)
        self._select_serial = QPushButton("Select all serial-bearing")
        self._select_serial.clicked.connect(self._select_all_serial_bearing)
        self._clear_selection = QPushButton("Clear selection")
        self._clear_selection.clicked.connect(self._clear_selection_rows)
        self._copy_serials = QPushButton("Copy selected serials")
        self._copy_serials.clicked.connect(self._copy_serials_clipboard)
        self._copy_mapping = QPushButton("Copy input → serial mapping")
        self._copy_mapping.clicked.connect(self._copy_mapping_clipboard)
        self._copy_details = QPushButton("Copy selected details")
        self._copy_details.clicked.connect(self._copy_details_clipboard)
        self._copy_unresolved = QPushButton("Copy unresolved inputs")
        self._copy_unresolved.clicked.connect(self._copy_unresolved_clipboard)

        helper_row = QHBoxLayout()
        helper_row.addWidget(self._select_resolved)
        helper_row.addWidget(self._select_serial)
        helper_row.addWidget(self._clear_selection)
        helper_row.addStretch()
        helper_row.addWidget(self._copy_serials)
        helper_row.addWidget(self._copy_mapping)
        helper_row.addWidget(self._copy_details)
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
        layout.addLayout(helper_row)
        layout.addWidget(self._copy_status)
        self._refresh_graph_note()
        self._update_action_states()

    def bind_services(self, controller: DeviceResolverController) -> None:
        self._controller = controller
        controller.resolve_completed.connect(self._resolve_done)
        controller.resolve_failed.connect(self._resolve_failed)
        controller.resolve_progress.connect(self._resolve_progress)

    def invalidate_state(self) -> None:
        self._batch = None
        self._flat_rows = ()
        self._selected_candidate_ids.clear()
        self._batch_stale = False
        self._resolve_busy = False
        self._status.clear()
        self._populate_table()
        self._update_action_states()

    def set_graph_policy(
        self,
        *,
        connected: bool,
        intune_read: bool,
        graph_generation: int,
        tenant_id: str | None,
    ) -> None:
        previous_generation = self._graph_generation
        previous_tenant = self._batch.tenant_id if self._batch else None
        self._graph_connected = connected
        self._intune_read = intune_read
        self._graph_generation = graph_generation
        if self._batch is not None and (
            not connected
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
        if self._graph_connected:
            if self._intune_read:
                self._graph_note.setText(
                    "Intune managed device read is available. "
                    "Entra and Autopilot correlation use optional permissions when granted."
                )
            else:
                self._graph_note.setText(
                    "Without Intune managed device read, only Autopilot serial lookup "
                    "may be available when that permission is granted."
                )
            self._graph_note.show()
            return
        self._graph_note.setText(
            "Connect to Microsoft Graph to resolve live device identities."
        )
        self._graph_note.show()

    def _resolve_enabled(self) -> bool:
        return (
            self._graph_connected
            and self._controller is not None
            and not self._resolve_busy
        )

    def _update_action_states(self) -> None:
        self._resolve.setEnabled(self._resolve_enabled())
        has_batch = self._batch is not None and not self._batch_stale
        selected = len(self._selected_candidate_ids) > 0
        copy_ok = has_batch and selected
        self._copy_serials.setEnabled(copy_ok)
        self._copy_mapping.setEnabled(copy_ok)
        self._copy_details.setEnabled(copy_ok)
        self._copy_unresolved.setEnabled(
            has_batch
            and self._batch is not None
            and bool(format_unresolved_inputs(self._batch).strip())
        )
        self._select_resolved.setEnabled(has_batch)
        self._select_serial.setEnabled(has_batch)
        self._clear_selection.setEnabled(has_batch)

    def _paste_clipboard(self) -> None:
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            self._input.setPlainText(clipboard.text())

    def _clear_all(self) -> None:
        if self._controller is not None:
            self._controller.invalidate_pending()
        self._input.clear()
        self.invalidate_state()

    def _start_resolve(self) -> None:
        if self._controller is None:
            return
        self._resolve_busy = True
        self._batch_stale = False
        self._status.setText("Resolving devices…")
        self._update_action_states()
        try:
            self._controller.start_resolve(self._input.toPlainText())
        except ValueError as error:
            self._resolve_busy = False
            self._status.setText(str(error))
            self._update_action_states()

    def _resolve_progress(self, done: int, total: int) -> None:
        self._status.setText(f"Resolving devices… {done} / {total}")

    def _resolve_done(self, payload: DeviceResolveCompletedPayload) -> None:
        self._resolve_busy = False
        self._batch = payload.batch
        self._flat_rows = flatten_batch(payload.batch)
        self._selected_candidate_ids = set(
            default_selected_candidate_ids(payload.batch)
        )
        counts = summary_counts(
            payload.batch,
            selected_candidate_ids=frozenset(self._selected_candidate_ids),
        )
        self._summary.setText(format_summary_text(counts))
        self._status.setText("Resolve complete.")
        self._populate_table()
        self._update_action_states()

    def _resolve_failed(self, message: str) -> None:
        self._resolve_busy = False
        self._status.setText(message)
        self._update_action_states()

    def _populate_table(self) -> None:
        self._populating_table = True
        self._table.setRowCount(0)
        if not self._flat_rows:
            self._populating_table = False
            return
        filter_text = self._filter.currentText()
        for row in self._flat_rows:
            if not self._row_visible(row, filter_text):
                continue
            table_row = self._table.rowCount()
            self._table.insertRow(table_row)
            candidate = row.candidate
            selectable = (
                candidate is not None and candidate_is_selectable(candidate)
            )
            use_item = QTableWidgetItem()
            if selectable:
                checked = (
                    candidate.candidate_id in self._selected_candidate_ids
                )
                use_item.setFlags(
                    Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
                )
                use_item.setCheckState(
                    Qt.CheckState.Checked
                    if checked
                    else Qt.CheckState.Unchecked
                )
                use_item.setData(_CANDIDATE_ID_ROLE, candidate.candidate_id)
            else:
                use_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                use_item.setData(Qt.ItemDataRole.DisplayRole, "—")
            use_item.setData(_ROW_ID_ROLE, row.row_id)
            self._table.setItem(table_row, 0, use_item)
            self._set_text(table_row, 1, row.original_input)
            self._set_text(table_row, 2, status_display(row.status))
            if candidate is None:
                self._set_text(table_row, 3, row.message or "")
                continue
            self._set_text(table_row, 3, candidate.device_name or "")
            self._set_text(table_row, 4, candidate.managed_device_name or "")
            self._set_text(table_row, 5, candidate.serial_number or "")
            self._set_text(table_row, 6, candidate.user_principal_name or "")
            os_text = candidate.operating_system or ""
            if candidate.os_version:
                os_text = f"{os_text} {candidate.os_version}".strip()
            self._set_text(table_row, 7, os_text)
            self._set_text(table_row, 8, candidate.compliance_state or "")
            self._set_text(table_row, 9, candidate.last_sync or "")
            sources = sources_label(candidate)
            sources_item = self._set_text(table_row, 10, sources)
            tooltip_parts = [
                f"Intune ID: {candidate.intune_managed_device_id or '—'}",
                f"Entra device ID: {candidate.entra_device_id or '—'}",
                f"Entra object ID: {candidate.entra_object_id or '—'}",
                f"Autopilot ID: {candidate.autopilot_object_id or '—'}",
                f"Group tag: {candidate.autopilot_group_tag or '—'}",
                f"Manufacturer: {candidate.manufacturer or '—'}",
                f"Model: {candidate.model or '—'}",
                f"Ownership: {candidate.owner_type or '—'}",
            ]
            if candidate.correlation_warnings:
                for warning in candidate.correlation_warnings:
                    tooltip_parts.append(warning)
            if candidate.conflict_messages:
                tooltip_parts.append(
                    "Conflicts: " + "; ".join(candidate.conflict_messages)
                )
            sources_item.setToolTip("\n".join(tooltip_parts))
        self._populating_table = False

    def _set_text(self, row: int, column: int, text: str) -> QTableWidgetItem:
        item = QTableWidgetItem(text)
        self._table.setItem(row, column, item)
        return item

    def _row_visible(self, row, filter_text: str) -> bool:
        if filter_text == "All":
            return True
        mapping = {
            "Resolved": DeviceResolveStatus.RESOLVED,
            "Multiple": DeviceResolveStatus.MULTIPLE,
            "Not found": DeviceResolveStatus.NOT_FOUND,
            "Partial": DeviceResolveStatus.PARTIAL,
            "Conflicts": DeviceResolveStatus.CONFLICT,
            "Errors": DeviceResolveStatus.ERROR,
        }
        expected = mapping.get(filter_text)
        return expected is not None and row.status is expected

    def _apply_filter(self, _text: str) -> None:
        self._populate_table()

    def _on_table_item_changed(self, item: QTableWidgetItem) -> None:
        if self._populating_table or item.column() != 0:
            return
        candidate_id = item.data(_CANDIDATE_ID_ROLE)
        if not candidate_id:
            return
        if item.checkState() is Qt.CheckState.Checked:
            self._selected_candidate_ids.add(str(candidate_id))
        else:
            self._selected_candidate_ids.discard(str(candidate_id))
        if self._batch is not None:
            counts = summary_counts(
                self._batch,
                selected_candidate_ids=frozenset(self._selected_candidate_ids),
            )
            self._summary.setText(format_summary_text(counts))
        self._update_action_states()

    def _select_resolved_singles(self) -> None:
        if self._batch is None:
            return
        self._selected_candidate_ids = set(
            default_selected_candidate_ids(self._batch)
        )
        self._populate_table()
        self._refresh_summary()
        self._update_action_states()

    def _select_all_serial_bearing(self) -> None:
        selected: set[str] = set()
        for row in self._flat_rows:
            if row.candidate and candidate_is_selectable(row.candidate):
                selected.add(row.candidate.candidate_id)
        self._selected_candidate_ids = selected
        self._populate_table()
        self._refresh_summary()
        self._update_action_states()

    def _clear_selection_rows(self) -> None:
        self._selected_candidate_ids.clear()
        self._populate_table()
        self._refresh_summary()
        self._update_action_states()

    def _refresh_summary(self) -> None:
        if self._batch is None:
            return
        counts = summary_counts(
            self._batch,
            selected_candidate_ids=frozenset(self._selected_candidate_ids),
        )
        self._summary.setText(format_summary_text(counts))

    def _copy_serials_clipboard(self) -> None:
        text = format_selected_serials(
            self._flat_rows,
            frozenset(self._selected_candidate_ids),
        )
        QGuiApplication.clipboard().setText(text)
        self._copy_status.setText("Copied serial numbers to the clipboard.")

    def _copy_mapping_clipboard(self) -> None:
        text = format_input_serial_mapping(
            self._flat_rows,
            frozenset(self._selected_candidate_ids),
        )
        QGuiApplication.clipboard().setText(text)
        self._copy_status.setText("Copied input → serial mapping to the clipboard.")

    def _copy_details_clipboard(self) -> None:
        text = format_selected_details_tsv(
            self._flat_rows,
            frozenset(self._selected_candidate_ids),
        )
        QGuiApplication.clipboard().setText(text)
        self._copy_status.setText("Copied device details to the clipboard.")

    def _copy_unresolved_clipboard(self) -> None:
        if self._batch is None:
            return
        QGuiApplication.clipboard().setText(format_unresolved_inputs(self._batch))
        self._copy_status.setText("Copied unresolved inputs to the clipboard.")
