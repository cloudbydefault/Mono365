"""Intune device cleanup — read-only safety review."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mono365.actions.intune_cleanup import (
    DEFAULT_STALE_DAYS,
    IntuneCleanupCandidate,
    IntuneCleanupEligibility,
    IntuneDeleteEffect,
    autopilot_match_label,
    intune_cleanup_status_label,
    intune_effect_label,
    matches_stale_filter,
)
from mono365.actions.intune_device_delete import (
    BITLOCKER_WARNING,
    MIXED_EFFECT_MESSAGE,
    RETIRE_LIMIT_MESSAGE,
    WIPE_LIMIT_MESSAGE,
    validate_intune_delete_selection,
)
from mono365.ui.intune_cleanup_state import (
    IntuneCleanupController,
    IntuneCleanupPayload,
)
from mono365.ui.table_column_layout import (
    ColumnResizeKind,
    TableColumnSpec,
    attach_table_column_layout,
    checkbox_column,
)
from mono365.ui.widgets import PageHeader
from mono365.ui.workflow_lifecycle import WorkflowOperationScope

_ID_ROLE = Qt.ItemDataRole.UserRole + 1
_TABLE_MIN_HEIGHT = 330

BANNER_TEXT = (
    "Deleting an Intune managed device can trigger a Retire or Wipe, "
    "depending on platform and enrollment type. "
    "Delete can trigger Retire or Wipe on the client device. "
    "This is not a passive inventory cleanup."
)
REVIEW_TOOLTIP = (
    "Select eligible Intune devices with the same delete effect to review deletion."
)
REVIEW_READY_TOOLTIP = "Prepare Intune managed-device deletion in Action Center."
WIPE_WARNING_TEXT = (
    "WARNING — FACTORY RESET EFFECT\n\n"
    "Deleting this Intune device is expected to trigger a Wipe "
    "for this Android enrollment type.\n\n"
    "This can erase the device."
)
RETIRE_WARNING_TEXT = (
    "Deleting these Intune records is expected to trigger Retire. "
    "Company-managed data/settings can be removed from the devices. "
    "This does not delete the Microsoft Entra device record."
)


def _candidate_matches(candidate: IntuneCleanupCandidate, query: str) -> bool:
    needle = query.strip().casefold()
    if not needle:
        return True
    haystacks = (
        candidate.device_name,
        candidate.serial_number,
        candidate.user_principal_name,
        candidate.operating_system,
        candidate.owner_type,
        candidate.enrollment_type,
        candidate.managed_device_id,
    )
    return any(value and needle in value.casefold() for value in haystacks)


def _is_selectable(candidate: IntuneCleanupCandidate) -> bool:
    return candidate.eligibility is IntuneCleanupEligibility.ELIGIBLE


class IntuneCleanupView(QWidget):
    back_requested = pyqtSignal()
    review_requested = pyqtSignal(object)

    def __init__(self) -> None:
        super().__init__()
        self._controller: IntuneCleanupController | None = None
        self._graph_connected = False
        self._intune_read = False
        self._candidates: tuple[IntuneCleanupCandidate, ...] = ()
        self._by_id: dict[str, IntuneCleanupCandidate] = {}
        self._selected_order: list[str] = []
        self._populating = False
        self._workflow = WorkflowOperationScope()
        self._inventory_generation = 0

        back = QPushButton("← Devices")
        back.setObjectName("SecondaryAction")
        back.clicked.connect(self.back_requested.emit)
        header = PageHeader(
            "Intune device cleanup",
            "Review Intune managed devices. Delete can trigger Retire or Wipe.",
            trailing=back,
        )

        banner = QLabel(BANNER_TEXT)
        banner.setObjectName("DestructiveWarning")
        banner.setWordWrap(True)

        self._search = QLineEdit()
        self._search.setPlaceholderText(
            "Search device name, serial, user, OS…"
        )
        self._search.textChanged.connect(self._refresh_table)

        self._stale_days = QSpinBox()
        self._stale_days.setRange(1, 3650)
        self._stale_days.setValue(DEFAULT_STALE_DAYS)
        self._stale_days.valueChanged.connect(self._refresh_table)
        stale_label = QLabel("Last sync older than:")
        days_suffix = QLabel("days")
        self._show_all = QCheckBox("Show all devices")
        self._show_all.toggled.connect(self._refresh_table)
        filter_row = QHBoxLayout()
        filter_row.addWidget(stale_label)
        filter_row.addWidget(self._stale_days)
        filter_row.addWidget(days_suffix)
        filter_row.addWidget(self._show_all)
        filter_row.addStretch()

        self._status = QLabel("Connect to Microsoft Graph to load Intune devices.")
        self._status.setObjectName("Muted")
        self._status.setWordWrap(True)

        self._table = QTableWidget(0, 10)
        self._table.setHorizontalHeaderLabels(
            [
                "Select",
                "Device",
                "Serial",
                "User",
                "OS",
                "Ownership",
                "Enrollment",
                "Last sync",
                "Effect",
                "Cleanup status",
            ]
        )
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.itemChanged.connect(self._on_item_changed)
        attach_table_column_layout(
            self._table,
            settings_key="views.intune_cleanup.table",
            columns=(
                checkbox_column(),
                TableColumnSpec(default_width=180),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=100),
                TableColumnSpec(default_width=160),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=88),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=88),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=100),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=100),
                TableColumnSpec(kind=ColumnResizeKind.FIT_CONTENT, default_width=88),
                TableColumnSpec(default_width=140),
            ),
        )
        self._table.setMinimumHeight(_TABLE_MIN_HEIGHT)
        self._table.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )

        self._footer_counts = QLabel("0 selected · 0 eligible · 0 blocked")
        self._footer_counts.setObjectName("Muted")
        self._selection_warning = QLabel()
        self._selection_warning.setWordWrap(True)
        self._selection_warning.hide()
        self._review = QPushButton("Review in Action Center →")
        self._review.setObjectName("DestructiveAction")
        self._review.setEnabled(False)
        self._review.setToolTip(REVIEW_TOOLTIP)
        self._review.clicked.connect(self._review_clicked)
        footer = QHBoxLayout()
        footer.addWidget(self._footer_counts)
        footer.addStretch()
        footer.addWidget(self._review)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.setSpacing(12)
        layout.addWidget(header)
        layout.addWidget(banner)
        layout.addWidget(self._search)
        layout.addLayout(filter_row)
        layout.addWidget(self._status)
        layout.addWidget(self._table, 1)
        layout.addWidget(self._selection_warning)
        layout.addLayout(footer)

    def bind_services(self, controller: IntuneCleanupController) -> None:
        self._controller = controller
        controller.inventory_completed.connect(self._inventory_completed)
        controller.inventory_failed.connect(self._inventory_failed)

    def on_page_hidden(self) -> None:
        if self._controller is not None:
            self._controller.invalidate_pending()

    def set_graph_policy(
        self,
        *,
        connected: bool,
        intune_read: bool,
        graph_generation: int,
        tenant_id: str | None,
    ) -> None:
        self._graph_connected = connected
        self._intune_read = intune_read
        if not connected or not intune_read:
            if self._controller is not None:
                self._controller.invalidate_pending()
            self._reset_state()

    def begin_new_operation(self) -> None:
        self._workflow.bump()
        if self._controller is not None:
            self._controller.invalidate_pending()
        self._reset_state()

    def begin_inventory_load(self) -> None:
        self._inventory_generation = self._workflow.generation
        if self._controller is None:
            self._status.setText(
                "Connect to Microsoft Graph to load Intune devices."
            )
            return
        if not self._graph_connected or not self._intune_read:
            self._status.setText(
                "Intune managed-device read permission is required to load cleanup inventory."
            )
            return
        self._status.setText("Loading Intune devices…")
        try:
            self._controller.load_inventory()
        except ValueError as error:
            self._status.setText(str(error))

    def _reset_state(self) -> None:
        self._candidates = ()
        self._by_id = {}
        self._selected_order.clear()
        self._search.clear()
        self._table.setRowCount(0)
        self._status.setText("Connect to Microsoft Graph to load Intune devices.")
        self._selection_warning.hide()
        self._selection_warning.clear()
        self._update_footer()

    def _inventory_completed(self, payload: object) -> None:
        if not isinstance(payload, IntuneCleanupPayload):
            return
        if not self._workflow.accept(self._inventory_generation):
            return
        self._candidates = payload.candidates
        self._by_id = {row.managed_device_id: row for row in self._candidates}
        self._selected_order = [
            device_id for device_id in self._selected_order if device_id in self._by_id
        ]
        count = len(self._candidates)
        self._status.setText(f"{count} Intune devices loaded.")
        self._refresh_table()

    def _inventory_failed(self, message: str) -> None:
        self._candidates = ()
        self._by_id = {}
        self._table.setRowCount(0)
        self._status.setText(message)
        self._update_footer()

    def _visible_candidates(self) -> tuple[IntuneCleanupCandidate, ...]:
        query = self._search.text()
        stale_days = self._stale_days.value()
        show_all = self._show_all.isChecked()
        visible: list[IntuneCleanupCandidate] = []
        for row in self._candidates:
            if not matches_stale_filter(
                row, stale_days=stale_days, show_all=show_all
            ):
                continue
            if not _candidate_matches(row, query):
                continue
            visible.append(row)
        return tuple(visible)

    def _refresh_table(self, *_args) -> None:
        visible = self._visible_candidates()
        self._populating = True
        self._table.setRowCount(len(visible))
        for row, candidate in enumerate(visible):
            selectable = _is_selectable(candidate)
            check = QTableWidgetItem()
            if selectable:
                check.setFlags(
                    Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
                )
                check.setCheckState(
                    Qt.CheckState.Checked
                    if candidate.managed_device_id in self._selected_order
                    else Qt.CheckState.Unchecked
                )
            else:
                check.setFlags(Qt.ItemFlag.ItemIsEnabled)
                check.setText("—")
            check.setData(_ID_ROLE, candidate.managed_device_id)
            self._table.setItem(row, 0, check)
            values = (
                candidate.device_name or "—",
                candidate.serial_number or "—",
                candidate.user_principal_name or "—",
                candidate.operating_system or "—",
                candidate.owner_type or "—",
                candidate.enrollment_type or "—",
                candidate.last_sync or "—",
                intune_effect_label(candidate.effect),
                intune_cleanup_status_label(candidate),
            )
            tooltip = (
                f"Managed device ID: {candidate.managed_device_id}\n"
                f"Serial: {candidate.serial_number or '—'}\n"
                f"Entra device ID: {candidate.azure_ad_device_id or '—'}\n"
                f"Management state: {candidate.management_state or '—'}\n"
                f"{autopilot_match_label(candidate)}"
            )
            if candidate.autopilot_id:
                tooltip += f"\nAutopilot ID: {candidate.autopilot_id}"
            for column, value in enumerate(values, start=1):
                item = QTableWidgetItem(value)
                item.setData(_ID_ROLE, candidate.managed_device_id)
                item.setToolTip(tooltip)
                self._table.setItem(row, column, item)
        self._populating = False
        self._update_footer()

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._populating or item.column() != 0:
            return
        managed_id = item.data(_ID_ROLE)
        if not isinstance(managed_id, str):
            return
        candidate = self._by_id.get(managed_id)
        if candidate is None or not _is_selectable(candidate):
            return
        if item.checkState() is Qt.CheckState.Checked:
            if managed_id not in self._selected_order:
                self._selected_order.append(managed_id)
        elif managed_id in self._selected_order:
            self._selected_order.remove(managed_id)
        self._update_footer()

    def _update_footer(self) -> None:
        selected = len(self._selected_order)
        eligible = sum(1 for row in self._candidates if _is_selectable(row))
        blocked = len(self._candidates) - eligible
        self._footer_counts.setText(
            f"{selected} selected · {eligible} eligible · {blocked} blocked"
        )
        selected_rows = tuple(
            self._by_id[device_id]
            for device_id in self._selected_order
            if device_id in self._by_id
        )
        policy = validate_intune_delete_selection(selected_rows)
        ready = policy is None
        self._review.setEnabled(ready)
        self._review.setToolTip(REVIEW_READY_TOOLTIP if ready else (policy or REVIEW_TOOLTIP))
        self._update_selection_warning(selected_rows, policy)

    def _update_selection_warning(
        self,
        selected: tuple[IntuneCleanupCandidate, ...],
        policy: str | None,
    ) -> None:
        if policy in {
            MIXED_EFFECT_MESSAGE,
            RETIRE_LIMIT_MESSAGE,
            WIPE_LIMIT_MESSAGE,
        }:
            self._selection_warning.setObjectName("DestructiveWarning")
            self._selection_warning.setText(policy)
            self._selection_warning.show()
            self._selection_warning.style().unpolish(self._selection_warning)
            self._selection_warning.style().polish(self._selection_warning)
            return
        if not selected:
            self._selection_warning.hide()
            self._selection_warning.clear()
            return
        effect = selected[0].effect
        if effect is IntuneDeleteEffect.WIPE:
            self._selection_warning.setObjectName("DestructiveWarning")
            self._selection_warning.setText(WIPE_WARNING_TEXT)
            self._selection_warning.show()
        elif effect is IntuneDeleteEffect.RETIRE:
            self._selection_warning.setObjectName("Muted")
            text = RETIRE_WARNING_TEXT
            if any(
                (row.operating_system or "").casefold().startswith("win")
                for row in selected
            ):
                text = f"{text}\n\n{BITLOCKER_WARNING}"
            self._selection_warning.setText(text)
            self._selection_warning.show()
        else:
            self._selection_warning.hide()
            self._selection_warning.clear()
        self._selection_warning.style().unpolish(self._selection_warning)
        self._selection_warning.style().polish(self._selection_warning)

    def _review_clicked(self) -> None:
        candidates = tuple(
            self._by_id[device_id]
            for device_id in self._selected_order
            if device_id in self._by_id
        )
        if validate_intune_delete_selection(candidates) is not None:
            return
        self.review_requested.emit(candidates)
