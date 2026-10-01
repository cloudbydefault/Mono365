"""Intune device cleanup — read-only safety review."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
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
    autopilot_match_label,
    intune_cleanup_status_label,
    intune_effect_label,
    matches_stale_filter,
)
from mono365.ui.intune_cleanup_state import (
    IntuneCleanupController,
    IntuneCleanupPayload,
)

_ID_ROLE = Qt.ItemDataRole.UserRole + 1
_TABLE_MIN_HEIGHT = 330

BANNER_TEXT = (
    "Deleting an Intune managed device can trigger a Retire or Wipe, "
    "depending on platform and enrollment type. "
    "Delete can trigger Retire or Wipe on the client device. "
    "This is not a passive inventory cleanup."
)
REVIEW_TOOLTIP = (
    "Deletion execution will be enabled after destructive-action safety wiring."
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

    def __init__(self) -> None:
        super().__init__()
        self._controller: IntuneCleanupController | None = None
        self._graph_connected = False
        self._intune_read = False
        self._candidates: tuple[IntuneCleanupCandidate, ...] = ()
        self._by_id: dict[str, IntuneCleanupCandidate] = {}
        self._selected_order: list[str] = []
        self._populating = False

        title = QLabel("Intune device cleanup")
        title.setObjectName("PageTitle")
        back = QPushButton("← Devices")
        back.clicked.connect(self.back_requested.emit)
        header = QHBoxLayout()
        header.addWidget(title)
        header.addStretch()
        header.addWidget(back)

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
        header_view = self._table.horizontalHeader()
        header_view.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header_view.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header_view.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(7, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(8, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(9, QHeaderView.ResizeMode.Stretch)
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
        footer = QHBoxLayout()
        footer.addWidget(self._footer_counts)
        footer.addStretch()
        footer.addWidget(self._review)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 30, 32, 30)
        layout.addLayout(header)
        layout.addWidget(banner)
        layout.addWidget(self._search)
        layout.addLayout(filter_row)
        layout.addWidget(self._status)
        layout.addWidget(self._table, 1)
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

    def begin_inventory_load(self) -> None:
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
        self._update_footer()

    def _inventory_completed(self, payload: object) -> None:
        if not isinstance(payload, IntuneCleanupPayload):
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
