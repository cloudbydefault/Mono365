"""Current snapshot device inventory and targeting workspace."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mono365.current_data.devices import CurrentDeviceRepository
from mono365.current_data.models import DeviceSummary
from mono365.graph.models import LiveTargetResolution
from mono365.graph.store import LiveResolutionStore
from mono365.targets.models import TargetIdentity
from mono365.targets.selection import TargetSelectionStore
from mono365.ui.current_data_state import CurrentDataController
from mono365.ui.graph_state import GraphStateController
from mono365.ui.targets import TargetBasketDialog
from mono365.ui.table_column_layout import attach_table_column_layout, uniform_data_columns
from mono365.ui.widgets import PageHeader


class DeviceInventoryView(QWidget):
    back_requested = pyqtSignal()

    def __init__(
        self,
        controller: CurrentDataController,
        targets: TargetSelectionStore,
        resolutions: LiveResolutionStore | None = None,
        graph: GraphStateController | None = None,
        *,
        show_back: bool = True,
    ) -> None:
        super().__init__()
        self._controller = controller
        self._targets = targets
        self._graph = graph
        self._repository: CurrentDeviceRepository | None = None
        self._visible_devices: tuple[DeviceSummary, ...] = ()
        self._resolutions: dict[tuple[object, str], LiveTargetResolution] = {}

        back_button = QPushButton("← Devices")
        back_button.setObjectName("SecondaryAction")
        back_button.clicked.connect(self.back_requested.emit)
        heading = PageHeader(
            "Device inventory",
            "Browse current device records and live resolution evidence.",
            trailing=back_button if show_back else None,
        )

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(
            "Search device name, serial, IDs, or associated UPN…"
        )
        self.selected_button = QPushButton("Selected: 0")
        refresh_button = QPushButton("Refresh")
        toolbar = QHBoxLayout()
        toolbar.addWidget(self.search_input, 1)
        toolbar.addWidget(self.selected_button)
        toolbar.addWidget(refresh_button)

        self.status = QLabel("Load current device snapshots to begin.")
        self.status.setObjectName("Muted")
        self.live_status = QLabel("LIVE MICROSOFT GRAPH · Not validated")
        self.live_status.setObjectName("Muted")
        self.live_status.setWordWrap(True)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            (
                "Device",
                "Platform / OS",
                "Primary user",
                "Compliance",
                "Ownership",
                "Serial",
                "Last sync",
                "Snapshot",
            )
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        attach_table_column_layout(
            self.table,
            settings_key="views.device_inventory.table",
            columns=uniform_data_columns(8, default_width=120),
        )
        add_button = QPushButton("Add selected rows to Targets")
        add_button.setObjectName("PrimaryAction")

        footer = QHBoxLayout()
        footer.addWidget(add_button)
        footer.addStretch()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.setSpacing(12)
        layout.addWidget(heading)
        layout.addLayout(toolbar)
        layout.addWidget(self.status)
        layout.addWidget(self.live_status)
        layout.addWidget(self.table, 1)
        layout.addLayout(footer)

        self.search_input.textChanged.connect(self._filter)
        self.table.itemSelectionChanged.connect(self._show_live_status)
        add_button.clicked.connect(self._add_selected)
        self.selected_button.clicked.connect(self._open_targets)
        refresh_button.clicked.connect(controller.load_devices)
        controller.devices_loaded.connect(self.set_repository)
        controller.loading_started.connect(self._loading_started)
        controller.loading_failed.connect(self._loading_failed)
        targets.subscribe(self._targets_changed)
        if resolutions is not None:
            resolutions.subscribe(self._resolutions_changed)

    def set_repository(self, repository: CurrentDeviceRepository) -> None:
        self._repository = repository
        self.status.setText(
            f"{len(repository.devices)} device records from current snapshots · "
            "not authoritative live state"
        )
        self._filter()

    def _filter(self, _text: str = "") -> None:
        if self._repository is None:
            return
        self._visible_devices = self._repository.search(self.search_input.text())
        self.table.setRowCount(len(self._visible_devices))
        for row, device in enumerate(self._visible_devices):
            platform = " / ".join(
                value for value in (device.platform, device.operating_system) if value
            )
            values = (
                device.device_name or "—",
                platform or "—",
                device.associated_upn or "—",
                device.compliance or "—",
                device.ownership or "—",
                device.serial_number or "—",
                device.last_sync or "—",
                device.provenance.captured_at.strftime("%Y-%m-%d %H:%M"),
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(
                    f"Intune: {device.intune_device_id or 'Unavailable'}\n"
                    f"Entra: {device.entra_device_id or 'Unavailable'}\n"
                    f"Autopilot: {device.autopilot_object_id or 'Unavailable'}\n"
                    f"Source: {device.provenance.family}"
                )
                self.table.setItem(row, column, item)

    def _add_selected(self, _checked: bool = False) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()})
        targets: list[TargetIdentity] = []
        for row in rows:
            try:
                targets.append(TargetIdentity.from_device(self._visible_devices[row]))
            except ValueError:
                continue
        self._targets.add_many(targets)

    def _open_targets(self, _checked: bool = False) -> None:
        TargetBasketDialog(self._targets, self, graph=self._graph).exec()

    def _targets_changed(self, targets: tuple[TargetIdentity, ...]) -> None:
        self.selected_button.setText(f"Selected: {len(targets)}")

    def _resolutions_changed(
        self,
        resolutions: tuple[LiveTargetResolution, ...],
    ) -> None:
        self._resolutions = {
            resolution.target.selection_key: resolution
            for resolution in resolutions
        }
        self._show_live_status()

    def _show_live_status(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()})
        if len(rows) != 1:
            self.live_status.setText("LIVE MICROSOFT GRAPH · Not validated")
            return
        device = self._visible_devices[rows[0]]
        try:
            target = TargetIdentity.from_device(device)
        except ValueError:
            self.live_status.setText(
                "LIVE MICROSOFT GRAPH · Insufficient snapshot identity"
            )
            return
        resolution = self._resolutions.get(target.selection_key)
        if resolution is None:
            self.live_status.setText("LIVE MICROSOFT GRAPH · Not validated")
            return
        services = sorted({check.source for check in resolution.checks})
        evidence_lines = [
            check.message
            for check in resolution.checks
            if check.message
        ]
        detail = " · ".join(evidence_lines) if evidence_lines else "No extra evidence"
        self.live_status.setText(
            "LIVE MICROSOFT GRAPH · "
            f"{resolution.status.value.replace('_', ' ').title()} · "
            f"{', '.join(services) if services else 'No resolved service'} · "
            f"Validated {resolution.resolved_at:%H:%M} · {detail}"
        )

    def _loading_started(self, operation: str) -> None:
        if operation == "devices":
            self.status.setText("Loading current device snapshots…")

    def _loading_failed(self, operation: str, message: str) -> None:
        if operation == "devices":
            self.status.setText(f"Device data unavailable: {message}")
