"""Lifecycle tests for Resolve Devices controller and view."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime
from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QApplication

from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession
from mono365.tools.device_resolver import (
    DeviceResolutionBatch,
    DeviceResolveInputResult,
    DeviceResolveStatus,
)
from mono365.ui.device_resolver_state import (
    DeviceResolveCompletedPayload,
    DeviceResolverController,
)
from mono365.ui.views.resolve_devices import ResolveDevicesView


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _empty_batch(batch_id: str = "b1") -> DeviceResolutionBatch:
    return DeviceResolutionBatch(
        batch_id=batch_id,
        tenant_id="tenant-a",
        graph_generation=1,
        results=(
            DeviceResolveInputResult(
                row_id="r1",
                original_input="x",
                status=DeviceResolveStatus.NOT_FOUND,
                candidates=(),
                message=None,
                services_unavailable=(),
            ),
        ),
    )


def test_stale_completion_ignored(qapp) -> None:
    view = ResolveDevicesView()
    graph = MagicMock()
    graph.generation = 1
    graph.session = GraphSession(
        tenant_id="tenant-a",
        account_name=None,
        username=None,
        home_account_id=None,
        granted_capabilities=frozenset({GraphCapability.INTUNE_MANAGED_DEVICES_READ}),
        connected_at=datetime(2026, 1, 1),
    )
    controller = DeviceResolverController(graph)
    view.bind_services(controller)
    view._batch = _empty_batch("old")
    controller._resolve_token = 2
    payload = DeviceResolveCompletedPayload(
        batch=_empty_batch("new"),
        resolve_token=1,
    )
    received: list[DeviceResolutionBatch] = []
    controller.resolve_completed.connect(
        lambda value: received.append(value.batch)
    )
    from mono365.ui.device_resolver_state import _DeviceWorker

    worker = _DeviceWorker(lambda: payload, kind="resolve", token=1, generation=1)
    controller._resolve_done(worker, payload)
    assert received == []
    assert view._batch.batch_id == "old"


def test_clear_invalidates(qapp) -> None:
    view = ResolveDevicesView()
    graph = MagicMock()
    controller = DeviceResolverController(graph)
    view.bind_services(controller)
    view._batch = _empty_batch()
    view._clear_all()
    assert view._batch is None
    assert controller._resolve_token == 1


def test_stale_batch_disables_copy(qapp) -> None:
    view = ResolveDevicesView()
    view._batch = _empty_batch()
    view._batch_stale = True
    view._update_action_states()
    assert not view._copy_serials.isEnabled()


def test_graph_generation_marks_stale(qapp) -> None:
    view = ResolveDevicesView()
    view._batch = _empty_batch()
    view._batch_stale = False
    view.set_graph_policy(
        connected=True,
        intune_read=True,
        graph_generation=99,
        tenant_id="tenant-a",
    )
    assert view._batch_stale
