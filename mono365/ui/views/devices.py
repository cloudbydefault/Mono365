"""Devices hub and stacked device workflows."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from mono365.graph.store import LiveResolutionStore
from mono365.targets.selection import TargetSelectionStore
from mono365.ui.current_data_state import CurrentDataController
from mono365.ui.graph_state import GraphStateController
from mono365.ui.views.autopilot_assignment import AutopilotAssignmentView
from mono365.ui.views.device_inventory import DeviceInventoryView


class DevicesHubPage(QWidget):
    inventory_requested = pyqtSignal()
    autopilot_assignment_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        title = QLabel("Devices")
        title.setObjectName("PageTitle")
        description = QLabel(
            "Device inventory, Autopilot assignment, and planned cleanup utilities."
        )
        description.setObjectName("Muted")
        description.setWordWrap(True)
        inventory_card = self._utility_card(
            "Device inventory",
            "Browse current device records and live resolution evidence.",
            self.inventory_requested.emit,
            enabled=True,
        )
        autopilot_card = self._utility_card(
            "Autopilot assignment",
            "Assign one user to one or more Windows Autopilot devices.",
            self.autopilot_assignment_requested.emit,
            enabled=True,
        )
        autopilot_cleanup_card = self._planned_card(
            "Autopilot device cleanup",
            "Planned",
        )
        intune_cleanup_card = self._planned_card(
            "Intune device cleanup",
            "Planned",
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 30, 32, 30)
        layout.setSpacing(12)
        layout.addWidget(title)
        layout.addWidget(description)
        layout.addWidget(autopilot_card)
        layout.addWidget(autopilot_cleanup_card)
        layout.addWidget(intune_cleanup_card)
        layout.addWidget(inventory_card)
        layout.addStretch()

    def _utility_card(self, title: str, detail: str, handler, *, enabled: bool) -> QFrame:
        frame = QFrame()
        frame.setObjectName("Panel")
        heading = QLabel(title)
        heading.setObjectName("PanelValue")
        body = QLabel(detail)
        body.setObjectName("Muted")
        body.setWordWrap(True)
        button = QPushButton("Open")
        button.setEnabled(enabled)
        button.clicked.connect(handler)
        inner = QVBoxLayout(frame)
        inner.setContentsMargins(16, 14, 16, 14)
        inner.setSpacing(8)
        inner.addWidget(heading)
        inner.addWidget(body)
        inner.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
        return frame

    def _planned_card(self, title: str, detail: str) -> QFrame:
        frame = QFrame()
        frame.setObjectName("Panel")
        heading = QLabel(title)
        heading.setObjectName("PanelValue")
        body = QLabel(detail)
        body.setObjectName("Muted")
        body.setWordWrap(True)
        button = QPushButton("Planned")
        button.setEnabled(False)
        inner = QVBoxLayout(frame)
        inner.setContentsMargins(16, 14, 16, 14)
        inner.setSpacing(8)
        inner.addWidget(heading)
        inner.addWidget(body)
        inner.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
        return frame


class DevicesView(QWidget):
    """Stacked Devices hub, inventory, and Autopilot assignment."""

    def __init__(
        self,
        controller: CurrentDataController,
        targets: TargetSelectionStore,
        resolutions: LiveResolutionStore | None = None,
        graph: GraphStateController | None = None,
    ) -> None:
        super().__init__()
        self._graph = graph
        self._stack = QStackedWidget()
        self._hub = DevicesHubPage()
        self.device_inventory_view = DeviceInventoryView(
            controller,
            targets,
            resolutions,
            graph,
        )
        self.autopilot_assignment_view = AutopilotAssignmentView()
        self._stack.addWidget(self._hub)
        self._stack.addWidget(self.device_inventory_view)
        self._stack.addWidget(self.autopilot_assignment_view)
        self._hub.inventory_requested.connect(self.open_device_inventory)
        self._hub.autopilot_assignment_requested.connect(self.open_autopilot_assignment)
        self.device_inventory_view.back_requested.connect(self._leave_inventory)
        self.autopilot_assignment_view.back_requested.connect(
            self._leave_autopilot_assignment
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._stack)

    def open_device_inventory(self) -> None:
        self._stack.setCurrentWidget(self.device_inventory_view)

    def open_autopilot_assignment(self) -> None:
        self._stack.setCurrentWidget(self.autopilot_assignment_view)
        self.autopilot_assignment_view.show_devices_page()
        self.autopilot_assignment_view.begin_inventory_load()

    def _leave_inventory(self) -> None:
        self._stack.setCurrentWidget(self._hub)

    def _leave_autopilot_assignment(self) -> None:
        self.autopilot_assignment_view.on_page_hidden()
        self._stack.setCurrentWidget(self._hub)

    def on_section_hidden(self) -> None:
        if self._stack.currentWidget() is self.autopilot_assignment_view:
            self.autopilot_assignment_view.on_page_hidden()
