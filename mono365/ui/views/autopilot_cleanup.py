"""Autopilot device cleanup — read-only safety review."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mono365.actions.autopilot_cleanup import (
    AutopilotCleanupCandidate,
    AutopilotCleanupEligibility,
    autopilot_cleanup_status_label,
    autopilot_intune_status_label,
)
from mono365.ui.autopilot_cleanup_state import (
    AutopilotCleanupController,
    AutopilotCleanupPayload,
)
from mono365.ui.workflow_lifecycle import WorkflowOperationScope

_ID_ROLE = Qt.ItemDataRole.UserRole + 1
_TABLE_MIN_HEIGHT = 330

BANNER_TEXT = (
    "This feature deregisters devices from Windows Autopilot. "
    "It does not delete Intune or Entra device records."
)
SUBTITLE_TEXT = (
    "Review Windows Autopilot registrations that may be safely "
    "deregistered. Intune-managed devices must be removed from "
    "Intune first."
)
INTUNE_PRESENT_REASON = (
    "Remove the linked Intune managed-device record before "
    "deregistering this Windows Autopilot device."
)
REVIEW_TOOLTIP = (
    "Select at least one eligible Autopilot registration to review deregistration."
)
REVIEW_READY_TOOLTIP = (
    "Prepare Autopilot deregistration in Action Center."
)


def _candidate_matches(candidate: AutopilotCleanupCandidate, query: str) -> bool:
    needle = query.strip().casefold()
    if not needle:
        return True
    haystacks = (
        candidate.serial_number,
        candidate.model,
        candidate.manufacturer,
        candidate.user_principal_name,
        candidate.group_tag,
        candidate.autopilot_id,
    )
    return any(value and needle in value.casefold() for value in haystacks)


def _is_selectable(candidate: AutopilotCleanupCandidate) -> bool:
    return candidate.eligibility is AutopilotCleanupEligibility.ELIGIBLE


class AutopilotCleanupView(QWidget):
    back_requested = pyqtSignal()
    review_requested = pyqtSignal(object)

    def __init__(self) -> None:
        super().__init__()
        self._controller: AutopilotCleanupController | None = None
        self._graph_connected = False
        self._autopilot_read = False
        self._intune_read = False
        self._candidates: tuple[AutopilotCleanupCandidate, ...] = ()
        self._by_id: dict[str, AutopilotCleanupCandidate] = {}
        self._selected_order: list[str] = []
        self._populating = False
        self._workflow = WorkflowOperationScope()
        self._inventory_generation = 0

        title = QLabel("Autopilot device cleanup")
        title.setObjectName("PageTitle")
        back = QPushButton("← Devices")
        back.clicked.connect(self.back_requested.emit)
        header = QHBoxLayout()
        header.addWidget(title)
        header.addStretch()
        header.addWidget(back)

        subtitle = QLabel(SUBTITLE_TEXT)
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)

        banner = QLabel(BANNER_TEXT)
        banner.setObjectName("DestructiveWarning")
        banner.setWordWrap(True)

        self._search = QLineEdit()
        self._search.setPlaceholderText(
            "Search serial, model, manufacturer, user, group tag…"
        )
        self._search.textChanged.connect(self._refresh_table)

        self._status = QLabel("Connect to Microsoft Graph to load Autopilot devices.")
        self._status.setObjectName("Muted")
        self._status.setWordWrap(True)

        self._table = QTableWidget(0, 8)
        self._table.setHorizontalHeaderLabels(
            [
                "Select",
                "Serial",
                "Model",
                "Assigned user",
                "Last contact",
                "Enrollment",
                "Intune status",
                "Cleanup status",
            ]
        )
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.itemChanged.connect(self._on_item_changed)
        header_view = self._table.horizontalHeader()
        header_view.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header_view.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header_view.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        header_view.setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
        self._table.setMinimumHeight(_TABLE_MIN_HEIGHT)
        self._table.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )

        self._footer_counts = QLabel("0 selected · 0 eligible · 0 blocked")
        self._footer_counts.setObjectName("Muted")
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
        layout.setContentsMargins(32, 30, 32, 30)
        layout.addLayout(header)
        layout.addWidget(subtitle)
        layout.addWidget(banner)
        layout.addWidget(self._search)
        layout.addWidget(self._status)
        layout.addWidget(self._table, 1)
        layout.addLayout(footer)

    def bind_services(self, controller: AutopilotCleanupController) -> None:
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
        autopilot_read: bool,
        intune_read: bool,
        graph_generation: int,
        tenant_id: str | None,
    ) -> None:
        self._graph_connected = connected
        self._autopilot_read = autopilot_read
        self._intune_read = intune_read
        if not connected or not autopilot_read:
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
                "Connect to Microsoft Graph to load Autopilot devices."
            )
            return
        if not self._graph_connected or not self._autopilot_read:
            self._status.setText(
                "Autopilot device read permission is required to load cleanup inventory."
            )
            return
        self._status.setText("Loading Autopilot devices…")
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
        self._status.setText("Connect to Microsoft Graph to load Autopilot devices.")
        self._update_footer()

    def _inventory_completed(self, payload: object) -> None:
        if not isinstance(payload, AutopilotCleanupPayload):
            return
        if not self._workflow.accept(self._inventory_generation):
            return
        self._candidates = payload.candidates
        self._by_id = {row.autopilot_id: row for row in self._candidates}
        kept = [device_id for device_id in self._selected_order if device_id in self._by_id]
        self._selected_order = kept
        count = len(self._candidates)
        self._status.setText(f"{count} Autopilot devices loaded.")
        self._refresh_table()

    def _inventory_failed(self, message: str) -> None:
        self._candidates = ()
        self._by_id = {}
        self._table.setRowCount(0)
        self._status.setText(message)
        self._update_footer()

    def _visible_candidates(self) -> tuple[AutopilotCleanupCandidate, ...]:
        query = self._search.text()
        return tuple(
            row for row in self._candidates if _candidate_matches(row, query)
        )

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
                    if candidate.autopilot_id in self._selected_order
                    else Qt.CheckState.Unchecked
                )
            else:
                check.setFlags(Qt.ItemFlag.ItemIsEnabled)
                check.setText("—")
            check.setData(_ID_ROLE, candidate.autopilot_id)
            self._table.setItem(row, 0, check)
            values = (
                candidate.serial_number or "—",
                candidate.model or "—",
                candidate.user_principal_name or "—",
                candidate.last_contacted_date_time or "—",
                candidate.enrollment_state or "—",
                autopilot_intune_status_label(candidate),
                autopilot_cleanup_status_label(candidate),
            )
            tooltip = (
                f"Autopilot ID: {candidate.autopilot_id}\n"
                f"Serial: {candidate.serial_number or '—'}\n"
                f"Manufacturer: {candidate.manufacturer or '—'}\n"
                f"Model: {candidate.model or '—'}\n"
                f"Assigned user: {candidate.user_principal_name or '—'}\n"
                f"Group tag: {candidate.group_tag or '—'}\n"
                f"Enrollment: {candidate.enrollment_state or '—'}\n"
                f"Last contacted: {candidate.last_contacted_date_time or '—'}\n"
                f"Managed device ID: {candidate.managed_device_id or '—'}"
            )
            if candidate.matched_managed_device_id:
                tooltip += (
                    f"\nMatched Intune ID: {candidate.matched_managed_device_id}"
                )
            if candidate.correlation_method:
                tooltip += f"\nCorrelation: {candidate.correlation_method}"
            if candidate.eligibility is AutopilotCleanupEligibility.BLOCKED_INTUNE_PRESENT:
                tooltip += f"\n{INTUNE_PRESENT_REASON}"
            for column, value in enumerate(values, start=1):
                item = QTableWidgetItem(value)
                item.setData(_ID_ROLE, candidate.autopilot_id)
                item.setToolTip(tooltip)
                self._table.setItem(row, column, item)
        self._populating = False
        self._update_footer()

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._populating or item.column() != 0:
            return
        autopilot_id = item.data(_ID_ROLE)
        if not isinstance(autopilot_id, str):
            return
        candidate = self._by_id.get(autopilot_id)
        if candidate is None or not _is_selectable(candidate):
            return
        if item.checkState() is Qt.CheckState.Checked:
            if autopilot_id not in self._selected_order:
                self._selected_order.append(autopilot_id)
        elif autopilot_id in self._selected_order:
            self._selected_order.remove(autopilot_id)
        self._update_footer()

    def _update_footer(self) -> None:
        selected = len(self._selected_order)
        eligible = sum(1 for row in self._candidates if _is_selectable(row))
        blocked = len(self._candidates) - eligible
        self._footer_counts.setText(
            f"{selected} selected · {eligible} eligible · {blocked} blocked"
        )
        all_eligible = selected >= 1 and all(
            _is_selectable(self._by_id[device_id])
            for device_id in self._selected_order
            if device_id in self._by_id
        )
        self._review.setEnabled(all_eligible)
        self._review.setToolTip(
            REVIEW_READY_TOOLTIP if all_eligible else REVIEW_TOOLTIP
        )

    def _review_clicked(self) -> None:
        candidates = tuple(
            self._by_id[device_id]
            for device_id in self._selected_order
            if device_id in self._by_id
        )
        if not candidates or any(not _is_selectable(row) for row in candidates):
            return
        self.review_requested.emit(candidates)
