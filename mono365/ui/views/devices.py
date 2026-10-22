"""Devices hub and stacked device workflows."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QGridLayout,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from mono365.ui.theme import COLORS
from mono365.ui.widgets import ActionCard, PageHeader

from mono365.graph.store import LiveResolutionStore
from mono365.targets.selection import TargetSelectionStore
from mono365.ui.current_data_state import CurrentDataController
from mono365.ui.graph_state import GraphStateController
from mono365.ui.views.autopilot_assignment import AutopilotAssignmentView
from mono365.ui.views.autopilot_cleanup import AutopilotCleanupView
from mono365.ui.views.device_inventory import DeviceInventoryView
from mono365.ui.views.intune_cleanup import IntuneCleanupView


class DevicesHubPage(QWidget):
    inventory_requested = pyqtSignal()
    autopilot_assignment_requested = pyqtSignal()
    autopilot_cleanup_requested = pyqtSignal()
    intune_cleanup_requested = pyqtSignal()
    asset_handover_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        header = PageHeader(
            "Devices & Assets",
            "Device administration, Intune/Autopilot operations, and lightweight "
            "asset custody tracking.",
        )
        self.inventory_card = ActionCard(
            "Device inventory",
            "Browse current device records and live resolution evidence.",
            icon_name="list-bullets",
            accent=COLORS["accent"],
        )
        self.inventory_card.clicked.connect(self.inventory_requested.emit)
        self.autopilot_card = ActionCard(
            "Autopilot assignment",
            "Assign one user to one or more Windows Autopilot devices.",
            icon_name="user-plus",
            accent=COLORS["teal"],
        )
        self.autopilot_card.clicked.connect(self.autopilot_assignment_requested.emit)
        self.autopilot_cleanup_card = ActionCard(
            "Autopilot device cleanup",
            "Review Windows Autopilot registrations that may be safely deregistered.",
            icon_name="broom",
            accent=COLORS["warning"],
        )
        self.autopilot_cleanup_card.clicked.connect(self.autopilot_cleanup_requested.emit)
        self.intune_cleanup_card = ActionCard(
            "Intune device cleanup",
            "Review Intune managed devices. Delete can trigger Retire or Wipe.",
            icon_name="trash",
            accent=COLORS["danger"],
        )
        self.intune_cleanup_card.clicked.connect(self.intune_cleanup_requested.emit)
        self.asset_handover_card = ActionCard(
            "Asset Handover",
            "Track equipment supplied to and returned by users, with signed PDF records.",
            icon_name="handshake",
            accent=COLORS["accent_secondary"],
        )
        self.asset_handover_card.clicked.connect(self.asset_handover_requested.emit)
        grid = QGridLayout()
        grid.setSpacing(12)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.addWidget(self.inventory_card, 0, 0)
        grid.addWidget(self.autopilot_card, 0, 1)
        grid.addWidget(self.autopilot_cleanup_card, 1, 0)
        grid.addWidget(self.intune_cleanup_card, 1, 1)
        grid.addWidget(self.asset_handover_card, 2, 0)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.setSpacing(12)
        layout.addWidget(header)
        layout.addLayout(grid)
        layout.addStretch()


class DevicesView(QWidget):
    """Stacked Devices hub, inventory, Autopilot assignment, and handover."""

    asset_handover_requested = pyqtSignal()
    workflow_open_requested = pyqtSignal(str)
    nested_context_changed = pyqtSignal()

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
        self.autopilot_cleanup_view = AutopilotCleanupView()
        self.intune_cleanup_view = IntuneCleanupView()
        self._stack.addWidget(self._hub)
        self._stack.addWidget(self.device_inventory_view)
        self._stack.addWidget(self.autopilot_assignment_view)
        self._stack.addWidget(self.autopilot_cleanup_view)
        self._stack.addWidget(self.intune_cleanup_view)
        self._hub.inventory_requested.connect(self.open_device_inventory)
        self._hub.autopilot_assignment_requested.connect(
            lambda: self.workflow_open_requested.emit("autopilot_assignment")
        )
        self._hub.autopilot_cleanup_requested.connect(
            lambda: self.workflow_open_requested.emit("autopilot_cleanup")
        )
        self._hub.intune_cleanup_requested.connect(
            lambda: self.workflow_open_requested.emit("intune_cleanup")
        )
        self._hub.asset_handover_requested.connect(self.asset_handover_requested.emit)
        self.device_inventory_view.back_requested.connect(self._leave_inventory)
        self.autopilot_assignment_view.back_requested.connect(
            self._leave_autopilot_assignment
        )
        self.autopilot_cleanup_view.back_requested.connect(self._leave_autopilot_cleanup)
        self.intune_cleanup_view.back_requested.connect(self._leave_intune_cleanup)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._stack)

    def nested_leaf(self) -> str:
        current = self._stack.currentWidget()
        if current is self.device_inventory_view:
            return "Device inventory"
        if current is self.autopilot_assignment_view:
            return "Autopilot assignment"
        if current is self.autopilot_cleanup_view:
            return "Autopilot device cleanup"
        if current is self.intune_cleanup_view:
            return "Intune device cleanup"
        return ""

    def open_device_inventory(self) -> None:
        self._stack.setCurrentWidget(self.device_inventory_view)
        self.nested_context_changed.emit()

    def open_autopilot_assignment(self) -> None:
        self._stack.setCurrentWidget(self.autopilot_assignment_view)
        self.autopilot_assignment_view.show_devices_page()
        self.autopilot_assignment_view.begin_inventory_load()
        self.nested_context_changed.emit()

    def open_autopilot_cleanup(self) -> None:
        self._stack.setCurrentWidget(self.autopilot_cleanup_view)
        self.autopilot_cleanup_view.begin_inventory_load()
        self.nested_context_changed.emit()

    def open_intune_cleanup(self) -> None:
        self._stack.setCurrentWidget(self.intune_cleanup_view)
        self.intune_cleanup_view.begin_inventory_load()
        self.nested_context_changed.emit()

    def _leave_inventory(self) -> None:
        self._stack.setCurrentWidget(self._hub)
        self.nested_context_changed.emit()

    def _leave_autopilot_assignment(self) -> None:
        self.autopilot_assignment_view.on_page_hidden()
        self._stack.setCurrentWidget(self._hub)
        self.nested_context_changed.emit()

    def _leave_autopilot_cleanup(self) -> None:
        self.autopilot_cleanup_view.on_page_hidden()
        self._stack.setCurrentWidget(self._hub)
        self.nested_context_changed.emit()

    def _leave_intune_cleanup(self) -> None:
        self.intune_cleanup_view.on_page_hidden()
        self._stack.setCurrentWidget(self._hub)
        self.nested_context_changed.emit()

    def on_section_hidden(self) -> None:
        current = self._stack.currentWidget()
        if current is self.autopilot_assignment_view:
            self.autopilot_assignment_view.on_page_hidden()
        elif current is self.autopilot_cleanup_view:
            self.autopilot_cleanup_view.on_page_hidden()
        elif current is self.intune_cleanup_view:
            self.intune_cleanup_view.on_page_hidden()
