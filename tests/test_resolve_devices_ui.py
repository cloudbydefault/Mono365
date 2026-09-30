"""Resolve Devices / Serials UI tests."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime
from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QApplication, QLabel, QSizePolicy

from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession
from mono365.tools.device_resolver import (
    DeviceResolutionBatch,
    DeviceResolveCandidate,
    DeviceResolveInputResult,
    DeviceResolveStatus,
    flatten_batch,
)
from mono365.ui.device_resolver_state import DeviceResolverController
from mono365.ui.views.resolve_devices import (
    RESOLVE_DEVICES_TABLE_MIN_HEIGHT_PX,
    ResolveDevicesView,
)
from mono365.ui.views.tools import ToolsHubPage, ToolsView


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _candidate(**kwargs) -> DeviceResolveCandidate:
    defaults = {
        "candidate_id": "c1",
        "intune_managed_device_id": "md-1",
        "device_name": "LAPTOP",
        "managed_device_name": "LAPTOP-M",
        "serial_number": "SERIAL1",
        "user_principal_name": "u@x.com",
        "operating_system": "Windows",
        "os_version": "11",
        "compliance_state": "compliant",
        "owner_type": "company",
        "last_sync": "2026-01-01",
        "entra_device_id": None,
        "entra_object_id": None,
        "autopilot_object_id": None,
        "autopilot_group_tag": None,
        "model": None,
        "manufacturer": None,
        "source_intune": True,
        "source_entra": False,
        "source_autopilot": False,
        "has_identity_conflict": False,
        "conflict_messages": (),
    }
    defaults.update(kwargs)
    return DeviceResolveCandidate(**defaults)


def _batch_result(status, candidates=()) -> DeviceResolutionBatch:
    return DeviceResolutionBatch(
        batch_id="b1",
        tenant_id="t1",
        graph_generation=1,
        results=(
            DeviceResolveInputResult(
                row_id="r1",
                original_input="input",
                status=status,
                candidates=candidates,
                message=None,
                services_unavailable=(),
            ),
        ),
    )


def test_tools_hub_exposes_resolve_devices(qapp) -> None:
    hub = ToolsHubPage()
    labels = [label.text() for label in hub.findChildren(QLabel)]
    assert "Resolve Devices / Serials" in labels
    tools = ToolsView()
    assert tools.resolve_devices_view is not None


def test_table_expands(qapp) -> None:
    view = ResolveDevicesView()
    assert view._table.minimumHeight() == RESOLVE_DEVICES_TABLE_MIN_HEIGHT_PX
    assert view._table.sizePolicy().verticalPolicy() is QSizePolicy.Policy.Expanding


def test_resolve_requires_graph(qapp) -> None:
    view = ResolveDevicesView()
    view.bind_services(DeviceResolverController(MagicMock(session=None)))
    view.set_graph_policy(
        connected=False,
        intune_read=False,
        graph_generation=0,
        tenant_id=None,
    )
    assert not view._resolve.isEnabled()


def test_single_resolved_selected_by_default(qapp) -> None:
    view = ResolveDevicesView()
    batch = _batch_result(DeviceResolveStatus.RESOLVED, (_candidate(),))
    view._batch = batch
    view._flat_rows = flatten_batch(batch)
    from mono365.tools.device_resolver import default_selected_candidate_ids

    view._selected_candidate_ids = set(default_selected_candidate_ids(batch))
    view._populate_table()
    item = view._table.item(0, 0)
    assert item.checkState().name == "Checked"


def test_multiple_unchecked_by_default(qapp) -> None:
    view = ResolveDevicesView()
    batch = _batch_result(
        DeviceResolveStatus.MULTIPLE,
        (
            _candidate(candidate_id="c1", serial_number="S1"),
            _candidate(candidate_id="c2", serial_number="S2"),
        ),
    )
    view._batch = batch
    view._flat_rows = flatten_batch(batch)
    view._selected_candidate_ids = set()
    view._populate_table()
    assert view._table.rowCount() == 2
    assert view._table.item(0, 0).checkState().name == "Unchecked"


def test_conflict_row_not_selectable(qapp) -> None:
    view = ResolveDevicesView()
    batch = _batch_result(
        DeviceResolveStatus.CONFLICT,
        (
            _candidate(
                has_identity_conflict=True,
                conflict_messages=("conflict",),
            ),
        ),
    )
    view._batch = batch
    view._flat_rows = flatten_batch(batch)
    view._populate_table()
    assert view._table.item(0, 0).text() == "—"


def test_filter_preserves_selection(qapp) -> None:
    view = ResolveDevicesView()
    batch = DeviceResolutionBatch(
        batch_id="b",
        tenant_id="t",
        graph_generation=1,
        results=(
            DeviceResolveInputResult(
                row_id="r1",
                original_input="a",
                status=DeviceResolveStatus.RESOLVED,
                candidates=(_candidate(candidate_id="c1"),),
                message=None,
                services_unavailable=(),
            ),
            DeviceResolveInputResult(
                row_id="r2",
                original_input="b",
                status=DeviceResolveStatus.NOT_FOUND,
                candidates=(),
                message=None,
                services_unavailable=(),
            ),
        ),
    )
    view._batch = batch
    view._flat_rows = flatten_batch(batch)
    view._selected_candidate_ids = {"c1"}
    view._apply_filter("Not found")
    view._apply_filter("All")
    assert "c1" in view._selected_candidate_ids
