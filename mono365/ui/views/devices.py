"""Current snapshot device inventory and targeting workspace."""

from __future__ import annotations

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
from mono365.targets.models import TargetIdentity
from mono365.targets.selection import TargetSelectionStore
from mono365.ui.current_data_state import CurrentDataController
from mono365.ui.targets import TargetBasketDialog


class DevicesView(QWidget):
    def __init__(
        self,
        controller: CurrentDataController,
        targets: TargetSelectionStore,
    ) -> None:
        super().__init__()
        self._controller = controller
        self._targets = targets
        self._repository: CurrentDeviceRepository | None = None
        self._visible_devices: tuple[DeviceSummary, ...] = ()

        heading = QLabel("Devices")
        heading.setObjectName("PageTitle")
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
        self.table.horizontalHeader().setStretchLastSection(True)
        add_button = QPushButton("Add selected rows to Targets")

        footer = QHBoxLayout()
        footer.addWidget(add_button)
        footer.addStretch()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 30, 32, 30)
        layout.addWidget(heading)
        layout.addLayout(toolbar)
        layout.addWidget(self.status)
        layout.addWidget(self.table, 1)
        layout.addLayout(footer)

        self.search_input.textChanged.connect(self._filter)
        add_button.clicked.connect(self._add_selected)
        self.selected_button.clicked.connect(self._open_targets)
        refresh_button.clicked.connect(controller.load_devices)
        controller.devices_loaded.connect(self.set_repository)
        controller.loading_started.connect(self._loading_started)
        controller.loading_failed.connect(self._loading_failed)
        targets.subscribe(self._targets_changed)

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
        TargetBasketDialog(self._targets, self).exec()

    def _targets_changed(self, targets: tuple[TargetIdentity, ...]) -> None:
        self.selected_button.setText(f"Selected: {len(targets)}")

    def _loading_started(self, operation: str) -> None:
        if operation == "devices":
            self.status.setText("Loading current device snapshots…")

    def _loading_failed(self, operation: str, message: str) -> None:
        if operation == "devices":
            self.status.setText(f"Device data unavailable: {message}")
