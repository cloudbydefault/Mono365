"""Operational history viewer backed by the local ActionAuditStore JSONL log."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from dataclasses import fields
from datetime import date
from pathlib import Path

from PyQt6.QtCore import QDate, QObject, QRunnable, QThreadPool, QTimer, Qt, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QAction, QGuiApplication
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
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

from mono365.actions.audit import (
    ActionAuditStore,
    AuditPageReadResult,
    AuditRecord,
    AuditTailSearchResult,
)
from mono365.actions.audit_search import audit_record_text_match, normalize_audit_search_needle
from mono365.ui.csv_safe import csv_formula_safe_cell
from mono365.ui.table_column_layout import TableColumnSpec, attach_table_column_layout
from mono365.ui.widgets import EmptyStateView, PageHeader

_PAGE_SIZE = 50
_MAX_TAIL_READ = 64 * 1024 * 1024
_DISK_SEARCH_MAX_MATCHES = 500
_PLACEHOLDER_DATE = QDate(1900, 1, 1)
_DISK_SEARCH_DEBOUNCE_MS = 400


def _target_summary(record: AuditRecord) -> str:
    return (
        record.target_upn
        or record.target_display_name
        or record.target_object_id
        or record.input_token
        or "—"
    )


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
    to_py = getattr(value, "toPython", None)
    if callable(to_py):
        try:
            py = to_py()
            if isinstance(py, date):
                return py
        except Exception:
            pass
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


class _AuditBackgroundLoader(QObject):
    """Loads audit pages and disk-tail searches off the UI thread."""

    page_loaded = pyqtSignal(object, int)
    search_loaded = pyqtSignal(object, int, int)

    class _PageRunnable(QRunnable):
        def __init__(
            self,
            store: ActionAuditStore,
            offset: int,
            page_size: int,
            max_bytes: int,
            generation: int,
            loader: QObject,
        ) -> None:
            super().__init__()
            self._store = store
            self._offset = offset
            self._page_size = page_size
            self._max_bytes = max_bytes
            self._generation = generation
            self._loader = loader

        def run(self) -> None:
            result = self._store.read_newest_first_page_result(
                self._offset,
                self._page_size,
                max_bytes_from_end=self._max_bytes,
            )
            self._loader.page_loaded.emit(result, self._generation)

    class _SearchRunnable(QRunnable):
        def __init__(
            self,
            store: ActionAuditStore,
            needle: str,
            generation: int,
            revision: int,
            loader: QObject,
        ) -> None:
            super().__init__()
            self._store = store
            self._needle = needle
            self._generation = generation
            self._revision = revision
            self._loader = loader

        def run(self) -> None:
            result = self._store.search_records_in_tail_result(
                self._needle,
                max_rows=_DISK_SEARCH_MAX_MATCHES,
                max_bytes_from_end=_MAX_TAIL_READ,
            )
            self._loader.search_loaded.emit(result, self._generation, self._revision)

    def __init__(self, store: ActionAuditStore) -> None:
        # Parent to QApplication so worker threads cannot emit after the Activity widget is destroyed.
        app = QApplication.instance()
        super().__init__(app)
        self._store = store

    def load_page(self, offset: int, page_size: int, generation: int) -> None:
        QThreadPool.globalInstance().start(
            _AuditBackgroundLoader._PageRunnable(
                self._store,
                offset,
                page_size,
                _MAX_TAIL_READ,
                generation,
                self,
            )
        )

    def search_disk(self, needle: str, generation: int, revision: int) -> None:
        QThreadPool.globalInstance().start(
            _AuditBackgroundLoader._SearchRunnable(
                self._store, needle, generation, revision, self
            )
        )


def _record_key(record: AuditRecord) -> tuple[str, str, str, str]:
    return (
        record.operation_id,
        record.completed_at,
        record.request_id or "",
        record.requested_change or "",
    )


def _merge_disk_and_buffer(
    buffer: list[AuditRecord],
    disk_rows: list[AuditRecord],
) -> list[AuditRecord]:
    """Union buffer and disk search hits by logical row key."""
    if not disk_rows:
        return list(buffer)
    index: dict[tuple[str, str, str, str], AuditRecord] = {
        _record_key(r): r for r in buffer
    }
    merged = list(buffer)
    for r in disk_rows:
        k = _record_key(r)
        if k not in index:
            index[k] = r
            merged.append(r)
    return merged


class ActivityView(QWidget):
    def __init__(self, audit_store: ActionAuditStore | None = None) -> None:
        super().__init__()
        self._audit: ActionAuditStore | None = audit_store
        self._buffer: list[AuditRecord] = []
        self._disk_search_rows: list[AuditRecord] = []
        self._last_tail_search: AuditTailSearchResult | None = None
        self._search_error: str | None = None
        self._search_revision = 0
        self._has_more = False
        self._history_incomplete = False
        self._read_error: str | None = None
        self._file_missing = False
        self._file_empty = False
        self._load_busy = False
        self._pending_reset = False
        self._refresh_queued = False
        self._load_generation = 0
        self._search_generation = 0
        self._loader = _AuditBackgroundLoader(
            audit_store if audit_store is not None else ActionAuditStore(Path()),
        )
        self._loader.page_loaded.connect(self._on_page_loaded)
        self._loader.search_loaded.connect(self._on_search_loaded)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(_DISK_SEARCH_DEBOUNCE_MS)
        self._search_timer.timeout.connect(self._run_disk_search)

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

        self._full_notice = QLabel()
        self._full_notice.setObjectName("Muted")
        self._full_notice.setWordWrap(True)
        self._full_notice.hide()

        panel = QVBoxLayout()
        panel.setContentsMargins(24, 22, 24, 24)
        panel.setSpacing(12)
        heading = PageHeader(
            "Activity",
            "Local operational history from this device (not Microsoft 365 tenant audit). "
            "Search scans the audit file tail (up to about 64 MB) asynchronously; load more "
            "extends the in-memory list for browsing.",
        )
        panel.addWidget(heading)
        panel.addLayout(filters)
        panel.addLayout(btn_row)
        panel.addWidget(self._full_notice)
        panel.addWidget(splitter, 1)

        self._panel = QFrame()
        self._panel.setLayout(panel)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self._empty)
        root.addWidget(self._panel)
        self._panel.hide()

        self._action_filter.currentIndexChanged.connect(self._rebuild_view)
        self._outcome_filter.currentIndexChanged.connect(self._rebuild_view)
        self._tenant_filter.currentIndexChanged.connect(self._rebuild_view)
        self._operator_filter.currentIndexChanged.connect(self._rebuild_view)
        self._date_from.dateChanged.connect(self._on_date_from_changed)
        self._date_to.dateChanged.connect(self._on_date_to_changed)

        def _search_text_changed() -> None:
            self._schedule_disk_search()
            self._rebuild_view()

        self._search.textChanged.connect(_search_text_changed)

        if audit_store is not None:
            self.set_audit_store(audit_store)

    def set_audit_store(self, audit_store: ActionAuditStore) -> None:
        self._audit = audit_store
        self._loader._store = audit_store
        self.refresh()

    def _schedule_disk_search(self) -> None:
        self._search_revision += 1
        self._disk_search_rows = []
        self._last_tail_search = None
        self._search_error = None
        self._search_timer.stop()
        self._search_timer.start()

    def _run_disk_search(self) -> None:
        if self._audit is None:
            return
        needle = self._search.text().strip()
        self._search_generation += 1
        gen = self._search_generation
        rev = self._search_revision
        if not needle:
            self._disk_search_rows = []
            self._last_tail_search = None
            self._search_error = None
            self._rebuild_view()
            return
        self._loader.search_disk(needle, gen, rev)

    def refresh(self) -> None:
        if self._audit is None:
            return
        self._load_generation += 1
        self._search_generation += 1
        self._search_revision += 1
        self._disk_search_rows = []
        self._last_tail_search = None
        self._search_error = None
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
        generation = self._load_generation
        if self._pending_reset:
            offset = 0
            self._buffer = []
            self._disk_search_rows = []
        else:
            offset = len(self._buffer)
        self._loader.load_page(offset, _PAGE_SIZE, generation)

    @pyqtSlot(object, int)
    def _on_page_loaded(self, result: AuditPageReadResult, generation: int) -> None:
        if generation != self._load_generation:
            # Superseded by a newer refresh — unblock and honour a queued reload.
            self._load_busy = False
            self._refresh_btn.setEnabled(True)
            if self._refresh_queued:
                self._refresh_queued = False
                self._pending_reset = True
                self._try_start_load()
            return
        self._load_busy = False
        self._refresh_btn.setEnabled(True)
        if self._audit is None:
            return
        if result.read_error is not None:
            self._read_error = result.read_error
            self._file_missing = False
            self._file_empty = False
            self._buffer = []
            self._has_more = False
            self._history_incomplete = False
            self._populate_filter_combos()
            self._rebuild_view()
            return
        self._read_error = None
        self._file_missing = result.file_missing
        self._file_empty = result.file_empty
        self._history_incomplete = result.history_incomplete

        offset = result.offset
        rows = list(result.rows)
        if self._pending_reset and offset != 0:
            self._try_start_load()
            return
        if offset == 0:
            self._buffer = rows
            self._pending_reset = False
            if self._refresh_queued:
                self._refresh_queued = False
                self._pending_reset = True
                self._try_start_load()
                return
        else:
            self._buffer.extend(rows)

        self._has_more = result.has_more
        self._load_more_btn.setEnabled(self._has_more)

        self._populate_filter_combos()
        self._rebuild_view()

    @pyqtSlot(object, int, int)
    def _on_search_loaded(
        self,
        result: AuditTailSearchResult,
        generation: int,
        revision: int,
    ) -> None:
        if generation != self._search_generation or revision != self._search_revision:
            return
        self._last_tail_search = result
        if result.read_error is not None:
            self._disk_search_rows = []
            self._search_error = result.read_error
        else:
            self._search_error = None
            self._disk_search_rows = list(result.rows)
        self._rebuild_view()

    def _load_more(self) -> None:
        if self._audit is None or self._load_busy or not self._has_more:
            return
        self._try_start_load()

    def _active_data_records(self) -> list[AuditRecord]:
        needle = self._search.text().strip()
        if needle:
            return _merge_disk_and_buffer(self._buffer, self._disk_search_rows)
        return list(self._buffer)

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
        pool = self._active_data_records()
        actions = list({r.action_label for r in pool})
        tenants = list({r.tenant_id for r in pool})
        outcomes = list({r.outcome for r in pool})
        operators = list(
            {
                (r.operator_upn or r.operator_object_id)
                for r in pool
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
        needle_cf = normalize_audit_search_needle(self._search.text())
        action = self._action_filter.currentData() or ""
        outcome = self._outcome_filter.currentData() or ""
        tenant = self._tenant_filter.currentData() or ""
        operator = self._operator_filter.currentData() or ""
        d_from = _qdate_to_date(self._date_from.date()) if self._date_from_set else None
        d_to = _qdate_to_date(self._date_to.date()) if self._date_to_set else None
        return needle_cf, action, outcome, tenant, operator, d_from, d_to

    def _record_passes_filters(self, record: AuditRecord) -> bool:
        (
            needle_cf,
            action_f,
            outcome_f,
            tenant_f,
            operator_f,
            d_from,
            d_to,
        ) = self._active_filters()
        if needle_cf and not audit_record_text_match(record, needle_cf):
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
        if d_from is not None:
            if day is None:
                return False
            if day < d_from:
                return False
        if d_to is not None:
            if day is None:
                return False
            if day > d_to:
                return False
        return True

    def _filtered_records(self) -> list[AuditRecord]:
        return [r for r in self._active_data_records() if self._record_passes_filters(r)]

    def _on_date_from_changed(self, qd: QDate) -> None:
        self._date_from_set = qd != _PLACEHOLDER_DATE
        self._rebuild_view()

    def _on_date_to_changed(self, qd: QDate) -> None:
        self._date_to_set = qd != _PLACEHOLDER_DATE
        self._rebuild_view()

    def _update_full_notice(self) -> None:
        parts: list[str] = []
        if self._read_error:
            parts.append(f"Could not read the audit log ({self._read_error}).")
        if self._search_error and self._search.text().strip():
            parts.append(f"Tail search failed: {self._search_error}")
        if self._history_incomplete and not self._read_error:
            parts.append(
                "The audit file is larger than the current tail read window; load more "
                "to extend the in-memory list, or rely on search to scan deeper in the tail."
            )
        needle = self._search.text().strip()
        if needle and self._last_tail_search is not None:
            ts = self._last_tail_search
            mb = max(1, ts.max_bytes_from_end)
            tail_mb = ts.tail_window_bytes / (1024 * 1024)
            cap_mb = mb / (1024 * 1024)
            parts.append(
                f"Tail search scanned {tail_mb:.2f} MB of the file"
                + (f" (cap {cap_mb:.0f} MB per pass)." if ts.file_size > ts.max_bytes_from_end else ".")
            )
            if ts.history_incomplete:
                parts.append(
                    "Not all bytes were scanned in one pass; some matches may require a narrower query "
                    "or loading more history."
                )
        if needle:
            parts.append(
                f"Search includes matches in the loaded list and up to {_DISK_SEARCH_MAX_MATCHES} "
                "additional hits from the audit file tail (not necessarily the full file)."
            )
            if len(self._disk_search_rows) >= _DISK_SEARCH_MAX_MATCHES:
                parts.append(
                    f"Disk search hit cap ({_DISK_SEARCH_MAX_MATCHES} rows); refine the query."
                )
        text = " ".join(p for p in parts if p).strip()
        if text:
            self._full_notice.setText(text)
            self._full_notice.show()
        else:
            self._full_notice.hide()

    def _rebuild_view(self) -> None:
        self._update_full_notice()
        if (
            self._load_busy
            and not self._buffer
            and self._read_error is None
            and not self._file_missing
            and not self._file_empty
        ):
            self._empty.hide()
            self._panel.show()
            self._tree.clear()
            self._detail.setPlainText("Loading activity history…")
            return
        if self._read_error:
            self._panel.hide()
            self._empty.show()
            self._empty.set_description(
                f"Activity history could not be loaded.\n{self._read_error}\n\n"
                "The audit file was not modified. Check permissions or disk errors."
            )
            self._tree.clear()
            self._detail.clear()
            return
        if self._file_missing:
            self._panel.hide()
            self._empty.show()
            self._empty.set_description(
                "No local audit history yet. Executed actions from Action Center append "
                "non-secret rows to your device’s activity_audit.jsonl."
            )
            self._tree.clear()
            self._detail.clear()
            return
        if self._file_empty:
            self._panel.hide()
            self._empty.show()
            self._empty.set_description(
                "The audit file exists but is empty — no operations have been recorded yet."
            )
            self._tree.clear()
            self._detail.clear()
            return

        filtered = self._filtered_records()
        if not self._buffer and not self._load_busy:
            self._panel.hide()
            self._empty.show()
            self._empty.set_description(
                "No local audit history yet. Executed actions from Action Center append "
                "non-secret rows to your device’s activity_audit.jsonl."
            )
            self._tree.clear()
            self._detail.clear()
            return
        self._empty.hide()
        self._panel.show()

        if not filtered:
            self._tree.clear()
            hint = ""
            if self._search.text().strip():
                hint = (
                    "\n\nIf an older action should appear, try Load more to extend the loaded "
                    "history, or narrow search—the disk tail scan may omit very old rows."
                )
            self._detail.setPlainText("No rows match the current filters." + hint)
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
            row = {
                name: csv_formula_safe_cell(getattr(rec, name)) for name in field_names
            }
            writer.writerow(row)
        try:
            Path(path).write_text(buffer.getvalue(), encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "Export failed", str(exc))
