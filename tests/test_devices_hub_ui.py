"""Devices & Assets hub navigation."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QApplication, QPushButton

from mono365.ui.current_data_state import CurrentDataController
from mono365.current_data.service import CurrentDataService
from mono365.targets.selection import TargetSelectionStore
from mono365.ui.views.devices import DevicesHubPage, DevicesView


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
    planned = [
        button
        for button in hub.findChildren(QPushButton)
        if button.text() == "Planned"
    ]
    assert planned == []
    open_buttons = [
        button for button in hub.findChildren(QPushButton) if button.text() == "Open"
    ]
    assert len(open_buttons) == 5
    assert all(button.isEnabled() for button in open_buttons)


def test_back_returns_to_hub(qapp) -> None:
    controller = CurrentDataController(CurrentDataService())
    view = DevicesView(controller, TargetSelectionStore())
    view.open_autopilot_assignment()
    view.autopilot_assignment_view.back_requested.emit()
    assert view._stack.currentWidget() is view._hub
