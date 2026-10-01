"""Cleanup controller stale-result suppression."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.ui.autopilot_cleanup_state import (
    AutopilotCleanupController,
    AutopilotCleanupPayload,
)
from mono365.ui.intune_cleanup_state import (
    IntuneCleanupController,
    IntuneCleanupPayload,
)


@pytest.fixture
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


def test_autopilot_cleanup_drops_stale_inventory(qapp) -> None:
    graph = MagicMock()
    graph.generation = 1
    session = MagicMock()
    session.tenant_id = "tenant-a"
    graph.session = session
    controller = AutopilotCleanupController(graph)
    received: list[object] = []
    controller.inventory_completed.connect(received.append)
    controller._inventory_token = 2
    worker = MagicMock()
    worker.token = 1
    worker.generation = 1
    worker.tenant_id = "tenant-a"
    controller._inventory_done(
        worker,
        AutopilotCleanupPayload(
            candidates=(),
            tenant_id="tenant-a",
            graph_generation=1,
            inventory_token=1,
        ),
    )
    assert received == []


def test_intune_cleanup_drops_stale_inventory(qapp) -> None:
    graph = MagicMock()
    graph.generation = 1
    session = MagicMock()
    session.tenant_id = "tenant-a"
    graph.session = session
    controller = IntuneCleanupController(graph)
    received: list[object] = []
    controller.inventory_completed.connect(received.append)
    controller._inventory_token = 2
    worker = MagicMock()
    worker.token = 1
    worker.generation = 1
    worker.tenant_id = "tenant-a"
    controller._inventory_done(
        worker,
        IntuneCleanupPayload(
            candidates=(),
            tenant_id="tenant-a",
            graph_generation=1,
            inventory_token=1,
            autopilot_inventory_complete=True,
        ),
    )
    assert received == []
