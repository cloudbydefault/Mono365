"""Autopilot assignment controller correlation."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.graph.models import LiveAutopilotDevice
from mono365.ui.autopilot_assignment_state import (
    AutopilotAssignmentController,
    AutopilotInventoryPayload,
)


@pytest.fixture
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def test_stale_inventory_result_dropped(qapp) -> None:
    graph = MagicMock()
    graph.generation = 1
    session = MagicMock()
    session.tenant_id = "tenant-a"
    graph.session = session
    graph.graph_client.return_value = MagicMock()
    controller = AutopilotAssignmentController(graph)
    received: list[object] = []
    controller.inventory_completed.connect(received.append)
    controller._inventory_token = 2
    worker = MagicMock()
    worker.token = 1
    worker.generation = 1
    worker.tenant_id = "tenant-a"
    payload = AutopilotInventoryPayload(
        devices=(),
        tenant_id="tenant-a",
        graph_generation=1,
        inventory_token=1,
    )
    controller._inventory_done(worker, payload)
    assert received == []
