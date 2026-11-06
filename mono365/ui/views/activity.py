"""Operational history viewer backed by the local ActionAuditStore JSONL log."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from dataclasses import fields
from datetime import date
from pathlib import Path

from PyQt6.QtCore import QDate, QObject, QRunnable, QThreadPool, Qt, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QAction, QGuiApplication
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDateEdit,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mono365.actions.audit import ActionAuditStore, AuditRecord
from mono365.ui.table_column_layout import TableColumnSpec, attach_table_column_layout
from mono365.ui.widgets import EmptyStateView, PageHeader

_PAGE_SIZE = 50
_MAX_TAIL_READ = 64 * 1024 * 1024
_PLACEHOLDER_DATE = QDate(1900, 1, 1)


def _target_summary(record: AuditRecord) -> str:
    return (
        record.target_upn
        or record.target_display_name
        or record.target_object_id
        or record.input_token
        or "—"
    )


def _record_matches_search(record: AuditRecord, needle: str) -> bool:
    if not needle:
        return True
    parts = (
        record.operation_id,
        record.action_id,
        record.action_label,
        record.tenant_id,
        record.operator_object_id,
        record.operator_upn or "",
        record.target_object_id or "",
        record.target_upn or "",
        record.target_display_name or "",
        record.input_token or "",
        record.request_id or "",
        record.target_serial_number or "",
        record.exchange_resource_identity or "",
        record.delegate_identity or "",
    )
    return any(needle in (p or "").lower() for p in parts)


def _parse_day(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _record_completed_day(record: AuditRecord) -> date | None:
    return _parse_day(record.completed_at)


def _qdate_to_date(value: QDate) -> date:
    py = value.toPython()
    if isinstance(py, date):
        return py
    return date(value.year(), value.month(), value.day())


def _format_audit_detail(record: AuditRecord) -> str:
    lines: list[str] = []
    for field in fields(AuditRecord):
        val = getattr(record, field.name)
        if val is None or val == "":
            continue
        lines.append(f"{field.name}: {val}")
    if not lines:
        return "(no fields)"
    return "\n".join(lines)


class _AuditPageLoader(QObject):
    """Loads audit pages off the UI thread; delivers results on the GUI thread."""

    page_loaded = pyqtSignal(object, int)

    class _Runnable(QRunnable):
        def __init__(
            self,
            store: ActionAuditStore,
            offset: int,
            page_size: int,
            loader: QObject,
        ) -> None:
            super().__init__()
            self._store = store
            self._offset = offset
            self._page_size = page_size
            self._loader = loader

        def run(self) -> None:
            try:
                rows = self._store.read_newest_first_page(
                    self._offset,
                    self._page_size,
                    max_bytes_from_end=_MAX_TAIL_READ,
                )
            except OSError:
                rows = ()
            # Do not use QTimer from a worker thread: deliver via queued signal to the GUI thread.
            self._loader.page_loaded.emit(rows, self._offset)

    def __init__(self, store: ActionAuditStore) -> None:
        super().__init__()
        self._store = store

    def load_page(self, offset: int, page_size: int) -> None:
        QThreadPool.globalInstance().start(
            _AuditPageLoader._Runnable(self._store, offset, page_size, self)
        )


class ActivityView(QWidget):
    def __init__(self, audit_store: ActionAuditStore | None = None) -> None:
        super().__init__()
        self._audit: ActionAuditStore | None = audit_store
        self._buffer: list[AuditRecord] = []
        self._has_more = False
        self._load_busy = False
        self._pending_reset = False
        self._refresh_queued = False
        self._loader = _AuditPageLoader(
            audit_store if audit_store is not None else ActionAuditStore(Path()),
        )
        self._loader.page_loaded.connect(self._on_page_loaded)

        self._empty = EmptyStateView(
            "Activity",
            "No local audit history yet. Executed actions from Action Center append "
            "non-secret rows to your device’s activity_audit.jsonl.",
        )

        self._search = QLineEdit()
        self._search.setPlaceholderText("Search UPN, name, operation ID, request ID, target…")
        self._action_filter = QComboBox()
        self._action_filter.addItem("All actions", "")
        self._outcome_filter = QComboBox()
        self._outcome_filter.addItem("All outcomes", "")
        self._tenant_filter = QComboBox()
        self._tenant_filter.addItem("All tenants", "")
        self._operator_filter = QComboBox()
        self._operator_filter.addItem("All operators", "")

        self._date_from = QDateEdit()
        self._date_from.setCalendarPopup(True)
        self._date_from.setSpecialValueText("Any")
        self._date_from.setDate(_PLACEHOLDER_DATE)
        self._date_from_set = False
        self._date_to = QDateEdit()
        self._date_to.setCalendarPopup(True)
        self._date_to.setSpecialValueText("Any")
        self._date_to.setDate(_PLACEHOLDER_DATE)
        self._date_to_set = False

        self._refresh_btn = QPushButton("Refresh")
        self._refresh_btn.clicked.connect(self.refresh)
        self._load_more_btn = QPushButton("Load more")
        self._load_more_btn.clicked.connect(self._load_more)
        self._export_btn = QPushButton("Export CSV…")
        self._export_btn.clicked.connect(self._export_csv)

        self._tree = QTreeWidget()
        self._tree.setColumnCount(7)
        self._tree.setHeaderLabels(
            (
                "When (completed)",
                "Action",
                "Target / summary",
                "Change / step",
                "Outcome",
                "Verification",
                "Operation / Request ID",
            )
        )
        self._tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._tree.setUniformRowHeights(True)
        self._tree.setAlternatingRowColors(True)
        self._tree.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self._tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._tree.customContextMenuRequested.connect(self._show_tree_menu)
        self._tree.itemSelectionChanged.connect(self._on_selection_changed)

        attach_table_column_layout(
            self._tree,
            settings_key="views.activity.history_tree",
            columns=(
                TableColumnSpec(default_width=160),
                TableColumnSpec(default_width=140),
                TableColumnSpec(default_width=200),
                TableColumnSpec(default_width=120),
                TableColumnSpec(default_width=88),
                TableColumnSpec(default_width=120),
                TableColumnSpec(default_width=240),
            ),
        )

        self._detail = QPlainTextEdit()
        self._detail.setReadOnly(True)
        self._detail.setPlaceholderText(
            "Select an operation or target row. This panel shows read-only fields from the "
            "local audit entry (Mono365 does not persist TAP secrets or passwords in this log)."
        )
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setVerticalStretch(0)
        self._detail.setSizePolicy(policy)
        self._detail.setMinimumHeight(120)

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self._tree)
        splitter.addWidget(self._detail)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)

        filters = QGridLayout()
        filters.setContentsMargins(0, 0, 0, 0)
        filters.setHorizontalSpacing(12)
        filters.setVerticalSpacing(8)
        row = 0
        filters.addWidget(QLabel("Search"), row, 0)
        filters.addWidget(self._search, row, 1, 1, 3)
        row += 1
        filters.addWidget(QLabel("Action"), row, 0)
        filters.addWidget(self._action_filter, row, 1)
        filters.addWidget(QLabel("Outcome"), row, 2)
        filters.addWidget(self._outcome_filter, row, 3)
        row += 1
        filters.addWidget(QLabel("Tenant"), row, 0)
        filters.addWidget(self._tenant_filter, row, 1)
        filters.addWidget(QLabel("Operator"), row, 2)
        filters.addWidget(self._operator_filter, row, 3)
        row += 1
        filters.addWidget(QLabel("Completed from"), row, 0)
        filters.addWidget(self._date_from, row, 1)
        filters.addWidget(QLabel("Completed to"), row, 2)
        filters.addWidget(self._date_to, row, 3)

        btn_row = QHBoxLayout()
        btn_row.addWidget(self._refresh_btn)
        btn_row.addWidget(self._load_more_btn)
        btn_row.addWidget(self._export_btn)
        btn_row.addStretch(1)

        panel = QVBoxLayout()
        panel.setContentsMargins(24, 22, 24, 24)
        panel.setSpacing(12)
        heading = PageHeader(
            "Activity",
            "Local operational history from this device (not Microsoft 365 tenant audit).",
        )
        panel.addWidget(heading)
        panel.addLayout(filters)
        panel.addLayout(btn_row)
        panel.addWidget(splitter, 1)

        self._panel = QFrame()
        self._panel.setLayout(panel)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self._empty)
        root.addWidget(self._panel)
        self._panel.hide()

        self._search.textChanged.connect(self._rebuild_view)
        self._action_filter.currentIndexChanged.connect(self._rebuild_view)
        self._outcome_filter.currentIndexChanged.connect(self._rebuild_view)
        self._tenant_filter.currentIndexChanged.connect(self._rebuild_view)
        self._operator_filter.currentIndexChanged.connect(self._rebuild_view)
        self._date_from.dateChanged.connect(self._on_date_from_changed)
        self._date_to.dateChanged.connect(self._on_date_to_changed)

        if audit_store is not None:
            self.set_audit_store(audit_store)

    def set_audit_store(self, audit_store: ActionAuditStore) -> None:
        self._audit = audit_store
        self._loader._store = audit_store
        self.refresh()

    def refresh(self) -> None:
        if self._audit is None:
            return
        self._pending_reset = True
        if self._load_busy:
            self._refresh_queued = True
            return
        self._try_start_load()

    def _try_start_load(self) -> None:
        if self._audit is None or self._load_busy:
            return
        self._load_busy = True
        self._refresh_btn.setEnabled(False)
        self._load_more_btn.setEnabled(False)
        if self._pending_reset:
            offset = 0
        else:
            offset = len(self._buffer)
        self._loader.load_page(offset, _PAGE_SIZE)

    @pyqtSlot(object, int)
    def _on_page_loaded(self, rows: tuple[AuditRecord, ...], offset: int) -> None:
        self._load_busy = False
        self._refresh_btn.setEnabled(True)
        if self._audit is None:
            return
        if self._pending_reset and offset != 0:
            self._try_start_load()
            return
        if offset == 0:
            self._buffer = list(rows)
            self._pending_reset = False
            if self._refresh_queued:
                self._refresh_queued = False
                self._pending_reset = True
                self._try_start_load()
                return
        else:
            self._buffer.extend(rows)
        self._has_more = self._audit.has_more_older_rows(len(self._buffer))
        self._load_more_btn.setEnabled(self._has_more)

        self._populate_filter_combos()
        self._rebuild_view()

    def _load_more(self) -> None:
        if self._audit is None or self._load_busy or not self._has_more:
            return
        self._try_start_load()

    def _refill_combo(self, box: QComboBox, items: list[str], placeholder: str) -> None:
        current = box.currentData()
        box.blockSignals(True)
        box.clear()
        box.addItem(placeholder, "")
        for item in sorted(items, key=str.lower):
            box.addItem(item, item)
        index = box.findData(current)
        box.setCurrentIndex(max(0, index))
        box.blockSignals(False)

    def _populate_filter_combos(self) -> None:
        actions = list({r.action_label for r in self._buffer})
        tenants = list({r.tenant_id for r in self._buffer})
        outcomes = list({r.outcome for r in self._buffer})
        operators = list(
            {
                (r.operator_upn or r.operator_object_id)
                for r in self._buffer
                if r.operator_upn or r.operator_object_id
            }
        )
        self._refill_combo(self._action_filter, actions, "All actions")
        self._refill_combo(self._outcome_filter, outcomes, "All outcomes")
        self._refill_combo(self._tenant_filter, tenants, "All tenants")
        self._refill_combo(self._operator_filter, operators, "All operators")

    def _active_filters(
        self,
    ) -> tuple[str, str, str, str, str, date | None, date | None]:
        needle = self._search.text().strip().lower()
        action = self._action_filter.currentData() or ""
        outcome = self._outcome_filter.currentData() or ""
        tenant = self._tenant_filter.currentData() or ""
        operator = self._operator_filter.currentData() or ""
        d_from = _qdate_to_date(self._date_from.date()) if self._date_from_set else None
        d_to = _qdate_to_date(self._date_to.date()) if self._date_to_set else None
        return needle, action, outcome, tenant, operator, d_from, d_to

    def _record_passes_filters(self, record: AuditRecord) -> bool:
        (
            needle,
            action_f,
            outcome_f,
            tenant_f,
            operator_f,
            d_from,
            d_to,
        ) = self._active_filters()
        if not _record_matches_search(record, needle):
            return False
        if action_f and record.action_label != action_f:
            return False
        if outcome_f and record.outcome != outcome_f:
            return False
        if tenant_f and record.tenant_id != tenant_f:
            return False
        if operator_f:
            op = record.operator_upn or record.operator_object_id or ""
            if op != operator_f:
                return False
        day = _record_completed_day(record)
        if d_from is not None and day is not None and day < d_from:
            return False
        if d_to is not None and day is not None and day > d_to:
            return False
        return True

    def _filtered_records(self) -> list[AuditRecord]:
        return [r for r in self._buffer if self._record_passes_filters(r)]

    def _on_date_from_changed(self, qd: QDate) -> None:
        self._date_from_set = qd != _PLACEHOLDER_DATE
        self._rebuild_view()

    def _on_date_to_changed(self, qd: QDate) -> None:
        self._date_to_set = qd != _PLACEHOLDER_DATE
        self._rebuild_view()

    def _rebuild_view(self) -> None:
        filtered = self._filtered_records()
        if not self._buffer and not self._load_busy:
            self._panel.hide()
            self._empty.show()
            self._tree.clear()
            self._detail.clear()
            return
        self._empty.hide()
        self._panel.show()

        if not filtered:
            self._tree.clear()
            self._detail.setPlainText("No rows match the current filters.")
            return

        self._tree.clear()

        by_op: dict[str, list[AuditRecord]] = defaultdict(list)
        for r in filtered:
            by_op[r.operation_id].append(r)

        for op_id in sorted(
            by_op.keys(),
            key=lambda oid: max(by_op[oid], key=lambda x: x.completed_at).completed_at,
            reverse=True,
        ):
            group = by_op[op_id]
            group.sort(key=lambda r: r.completed_at, reverse=True)
            first = group[0]
            parent = QTreeWidgetItem(
                self._tree,
                [
                    first.completed_at,
                    first.action_label,
                    f"{len(group)} target(s)",
                    "—",
                    "—",
                    "—",
                    op_id,
                ],
            )
            parent.setData(0, Qt.ItemDataRole.UserRole, "group")
            parent.setExpanded(len(group) <= 8)
            for rec in group:
                rid = rec.request_id or "—"
                child = QTreeWidgetItem(
                    parent,
                    [
                        rec.completed_at,
                        rec.action_label,
                        _target_summary(rec),
                        rec.requested_change or "—",
                        rec.outcome,
                        rec.verification,
                        rid,
                    ],
                )
                child.setData(0, Qt.ItemDataRole.UserRole, rec)
        self._tree.expandToDepth(0)

    def _on_selection_changed(self) -> None:
        items = self._tree.selectedItems()
        if len(items) != 1:
            self._detail.clear()
            return
        item = items[0]
        record = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(record, AuditRecord):
            self._detail.setPlainText(_format_audit_detail(record))
            return
        if item.parent() is None and item.childCount() > 0:
            op_id = item.text(6)
            lines = [f"operation_id: {op_id}", "", "Targets:"]
            for i in range(item.childCount()):
                ch = item.child(i)
                rec = ch.data(0, Qt.ItemDataRole.UserRole)
                if isinstance(rec, AuditRecord):
                    lines.append(
                        f"- {_target_summary(rec)} · {rec.outcome} · {rec.completed_at}"
                    )
            self._detail.setPlainText("\n".join(lines))
            return
        self._detail.clear()

    def _show_tree_menu(self, position) -> None:  # noqa: ANN001
        menu = QMenu(self._tree)
        copy_action = QAction("Copy operation / request IDs", menu)
        copy_action.triggered.connect(self.copy_selection_ids)
        menu.addAction(copy_action)
        menu.exec(self._tree.viewport().mapToGlobal(position))

    def copy_selection_ids(self) -> None:
        items = self._tree.selectedItems()
        lines: list[str] = []
        for item in items:
            rec = item.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(rec, AuditRecord):
                if rec.operation_id:
                    lines.append(f"operation_id={rec.operation_id}")
                if rec.request_id:
                    lines.append(f"request_id={rec.request_id}")
            elif item.parent() is None:
                op_id = item.text(6)
                lines.append(f"operation_id={op_id}")
            else:
                req = item.text(6)
                parent = item.parent()
                op_id = parent.text(6) if parent is not None else ""
                if op_id:
                    lines.append(f"operation_id={op_id}")
                if req and req != "—":
                    lines.append(f"request_id={req}")
        text = "\n".join(dict.fromkeys(lines))
        if text and QGuiApplication.clipboard():
            QGuiApplication.clipboard().setText(text)

    def _export_csv(self) -> None:
        records = self._filtered_records()
        if not records:
            QMessageBox.information(self, "Export", "Nothing to export for the current filters.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export activity CSV",
            "mono365_activity_export.csv",
            "CSV (*.csv)",
        )
        if not path:
            return
        field_names = [f.name for f in fields(AuditRecord)]
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=field_names, extrasaction="ignore")
        writer.writeheader()
        for rec in records:
            row = {name: getattr(rec, name) for name in field_names}
            writer.writerow(row)
        try:
            Path(path).write_text(buffer.getvalue(), encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "Export failed", str(exc))
