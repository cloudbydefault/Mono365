"""Recent operational activity from the local audit log."""

from __future__ import annotations

from PyQt6.QtWidgets import QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget

from mono365.actions.audit import ActionAuditStore, AuditRecord
from mono365.ui.table_column_layout import attach_table_column_layout, uniform_data_columns
from mono365.ui.widgets import EmptyStateView, PageHeader


class ActivityView(QWidget):
    def __init__(self, audit_store: ActionAuditStore | None = None) -> None:
        super().__init__()
        self._audit = audit_store
        self._empty = EmptyStateView(
            "Activity",
            "Structured operation results and audit records will appear here.",
        )
        self._table = QTableWidget(0, 8)
        self._table.setHorizontalHeaderLabels(
            (
                "When",
                "Action",
                "Target",
                "Change / Step",
                "Outcome",
                "Verification",
                "Tenant",
                "Operation",
            )
        )
        self._table.verticalHeader().setVisible(False)
        attach_table_column_layout(
            self._table,
            settings_key="views.activity.table",
            columns=uniform_data_columns(8, default_width=120),
        )
        panel = QVBoxLayout()
        panel.setContentsMargins(24, 22, 24, 24)
        panel.setSpacing(12)
        heading = PageHeader(
            "Activity",
            "Structured operation results from the local audit log.",
        )
        panel.addWidget(heading)
        panel.addWidget(self._table, 1)
        self._panel = QWidget()
        self._panel.setLayout(panel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._empty)
        layout.addWidget(self._panel)
        self._panel.hide()

    def set_audit_store(self, audit_store: ActionAuditStore) -> None:
        self._audit = audit_store
        self.refresh()

    def refresh(self) -> None:
        if self._audit is None:
            return
        records = self._audit.recent()
        if not records:
            self._panel.hide()
            self._empty.show()
            return
        self._empty.hide()
        self._panel.show()
        self._table.setRowCount(len(records))
        for row, record in enumerate(records):
            target = record.target_upn or record.target_display_name or record.target_object_id or "—"
            values = (
                record.completed_at,
                record.action_label,
                target,
                record.requested_change or "—",
                record.outcome,
                record.verification,
                record.tenant_id,
                record.operation_id,
            )
            for column, value in enumerate(values):
                self._table.setItem(row, column, QTableWidgetItem(str(value)))
