"""Devices & Assets hub navigation."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.ui.current_data_state import CurrentDataController
from mono365.current_data.service import CurrentDataService
from mono365.targets.selection import TargetSelectionStore
from mono365.ui.views.devices import DevicesHubPage, DevicesView
from mono365.ui.widgets import ActionCard


@pytest.fixture
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def test_devices_hub_exists(qapp) -> None:
    from PyQt6.QtWidgets import QLabel

    hub = DevicesHubPage()
    labels = [w.text() for w in hub.findChildren(QLabel)]
    assert "Devices & Assets" in labels
    assert "Autopilot assignment" in labels
    assert "Device inventory" in labels
    assert "Autopilot device cleanup" in labels
    assert "Intune device cleanup" in labels
    assert "Asset Handover" in labels


def test_inventory_reachable(qapp) -> None:
    controller = CurrentDataController(CurrentDataService())
    view = DevicesView(controller, TargetSelectionStore())
    view.open_device_inventory()
    assert view._stack.currentWidget() is view.device_inventory_view


def test_autopilot_card_opens_workflow(qapp) -> None:
    controller = CurrentDataController(CurrentDataService())
    view = DevicesView(controller, TargetSelectionStore())
    view.open_autopilot_assignment()
    assert view._stack.currentWidget() is view.autopilot_assignment_view


def test_cleanup_cards_enabled(qapp) -> None:
    hub = DevicesHubPage()
    cards = hub.findChildren(ActionCard)
    assert [card.title() for card in cards] == [
        "Device inventory",
        "Autopilot assignment",
        "Autopilot device cleanup",
        "Intune device cleanup",
        "Asset Handover",
    ]
    assert all(card.isEnabled() for card in cards)


def test_hub_action_cards_emit_navigation(qapp) -> None:
    hub = DevicesHubPage()
    received: list[str] = []
    hub.inventory_requested.connect(lambda: received.append("inventory"))
    hub.autopilot_assignment_requested.connect(lambda: received.append("autopilot"))
    hub.inventory_card.click()
    hub.autopilot_card.click()
    assert received == ["inventory", "autopilot"]


def test_back_returns_to_hub(qapp) -> None:
    controller = CurrentDataController(CurrentDataService())
    view = DevicesView(controller, TargetSelectionStore())
    view.open_autopilot_assignment()
    view.autopilot_assignment_view.back_requested.emit()
    assert view._stack.currentWidget() is view._hub
