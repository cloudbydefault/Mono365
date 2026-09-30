"""Domain tests for Resolve Devices / Serials."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock

import pytest

from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import (
    GraphErrorDetails,
    GraphNetworkError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.models import (
    GraphSession,
    LiveAutopilotDevice,
    LiveDirectoryDevice,
    LiveManagedDevice,
)
from mono365.tools.device_resolver import (
    MAX_DEVICE_RESOLVE_ROWS,
    DeviceResolveStatus,
    candidate_is_selectable,
    default_selected_candidate_ids,
    flatten_batch,
    format_input_serial_mapping,
    format_selected_serials,
    parse_device_resolver_input,
    resolve_device_batch,
)


def _session(*caps: GraphCapability) -> GraphSession:
    return GraphSession(
        tenant_id="tenant-1",
        account_name=None,
        username=None,
        home_account_id=None,
        granted_capabilities=frozenset(caps),
        connected_at=datetime(2026, 1, 1),
    )


_ALL = (
    GraphCapability.INTUNE_MANAGED_DEVICES_READ,
    GraphCapability.ENTRA_DEVICES_READ,
    GraphCapability.AUTOPILOT_DEVICES_READ,
)


def _managed(
    device_id: str = "md-1",
    *,
    serial: str = "SERIAL1",
    name: str = "LAPTOP",
    managed_name: str = "LAPTOP-M",
    upn: str = "u@x.com",
    entra: str = "entra-1",
) -> LiveManagedDevice:
    return LiveManagedDevice(
        id=device_id,
        device_name=name,
        azure_ad_device_id=entra,
        serial_number=serial,
        user_principal_name=upn,
        operating_system="Windows",
        compliance_state="compliant",
        owner_type="company",
        last_sync="2026-01-01",
        managed_device_name=managed_name,
        model="M",
        manufacturer="Lenovo",
        os_version="11",
    )


class FakeDevices:
    def __init__(self) -> None:
        self.by_serial: dict[str, tuple[LiveManagedDevice, ...]] = {}
        self.by_name: dict[str, tuple[LiveManagedDevice, ...]] = {}
        self.by_managed: dict[str, tuple[LiveManagedDevice, ...]] = {}
        self.by_upn: dict[str, tuple[LiveManagedDevice, ...]] = {}
        self.autopilot_serial: dict[str, tuple[LiveAutopilotDevice, ...]] = {}
        self.directory: dict[str, tuple[LiveDirectoryDevice, ...]] = {}

    def find_managed_by_serial(self, serial: str):
        return self.by_serial.get(serial.strip().casefold(), ())

    def find_managed_by_device_name(self, name: str):
        return self.by_name.get(name.strip().casefold(), ())

    def find_managed_by_managed_name(self, name: str):
        return self.by_managed.get(name.strip().casefold(), ())

    def find_managed_by_upn(self, upn: str):
        return self.by_upn.get(upn.strip().casefold(), ())

    def find_autopilot_by_serial(self, serial: str):
        return self.autopilot_serial.get(serial.strip().casefold(), ())

    def find_directory_by_device_id(self, device_id: str):
        return self.directory.get(device_id.strip().casefold(), ())


def test_parser_preserves_order_and_duplicates() -> None:
    rows = parse_device_resolver_input("a\n\nb\na\n")
    assert rows == ("a", "b", "a")


def test_parser_keeps_commas() -> None:
    rows = parse_device_resolver_input("a,b")
    assert rows == ("a,b",)


def test_parser_max_rows() -> None:
    text = "\n".join(f"line-{index}" for index in range(MAX_DEVICE_RESOLVE_ROWS + 1))
    with pytest.raises(ValueError):
        parse_device_resolver_input(text)


def test_serial_resolved() -> None:
    devices = FakeDevices()
    devices.by_serial["serial1"] = (_managed(),)
    batch = resolve_device_batch(
        ("SERIAL1",),
        devices,
        _session(*_ALL),
        tenant_id="tenant-1",
        graph_generation=1,
    )
    assert batch.results[0].status is DeviceResolveStatus.RESOLVED


def test_device_name_resolved() -> None:
    devices = FakeDevices()
    devices.by_name["laptop"] = (_managed(),)
    batch = resolve_device_batch(
        ("LAPTOP",),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    assert batch.results[0].status is DeviceResolveStatus.RESOLVED


def test_managed_name_resolved() -> None:
    devices = FakeDevices()
    devices.by_managed["laptop-m"] = (_managed(),)
    batch = resolve_device_batch(
        ("LAPTOP-M",),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    assert batch.results[0].status is DeviceResolveStatus.RESOLVED


def test_upn_single_resolved() -> None:
    devices = FakeDevices()
    devices.by_upn["u@x.com"] = (_managed(),)
    batch = resolve_device_batch(
        ("u@x.com",),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    assert batch.results[0].status is DeviceResolveStatus.RESOLVED


def test_upn_multiple() -> None:
    devices = FakeDevices()
    devices.by_upn["u@x.com"] = (
        _managed(device_id="1", name="A", serial="S1"),
        _managed(device_id="2", name="B", serial="S2"),
    )
    batch = resolve_device_batch(
        ("u@x.com",),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    assert batch.results[0].status is DeviceResolveStatus.MULTIPLE
    assert len(batch.results[0].candidates) == 2


def test_duplicate_name_multiple() -> None:
    devices = FakeDevices()
    devices.by_name["dup"] = (
        _managed(device_id="1", serial="S1"),
        _managed(device_id="2", serial="S2"),
    )
    batch = resolve_device_batch(
        ("DUP",),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    assert batch.results[0].status is DeviceResolveStatus.MULTIPLE


def test_not_found() -> None:
    batch = resolve_device_batch(
        ("missing",),
        FakeDevices(),
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    assert batch.results[0].status is DeviceResolveStatus.NOT_FOUND


def test_graph_network_error_is_error_not_not_found() -> None:
    devices = MagicMock()
    devices.find_managed_by_serial.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "offline")
    )
    batch = resolve_device_batch(
        ("SERIAL1",),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    assert batch.results[0].status is DeviceResolveStatus.ERROR


def test_autopilot_only_partial() -> None:
    devices = FakeDevices()
    devices.autopilot_serial["onlyap"] = (
        LiveAutopilotDevice(
            id="ap-1",
            serial_number="ONLYAP",
            group_tag="tag",
            azure_ad_device_id=None,
        ),
    )
    batch = resolve_device_batch(
        ("ONLYAP",),
        devices,
        _session(GraphCapability.AUTOPILOT_DEVICES_READ),
        tenant_id="t",
        graph_generation=1,
    )
    assert batch.results[0].status is DeviceResolveStatus.PARTIAL
    assert batch.results[0].candidates[0].source_autopilot
    assert not batch.results[0].candidates[0].source_intune


def test_entra_correlation() -> None:
    devices = FakeDevices()
    managed = _managed(entra="entra-1")
    devices.by_serial["serial1"] = (managed,)
    devices.directory["entra-1"] = (
        LiveDirectoryDevice(
            id="obj-1",
            device_id="entra-1",
            display_name="LAPTOP",
            operating_system="Windows",
        ),
    )
    batch = resolve_device_batch(
        ("SERIAL1",),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    assert batch.results[0].candidates[0].entra_object_id == "obj-1"


def test_entra_id_conflict() -> None:
    devices = FakeDevices()
    devices.by_serial["serial1"] = (_managed(entra="e1"),)
    devices.directory["e1"] = (
        LiveDirectoryDevice(
            id="obj",
            device_id="e2",
            display_name="X",
            operating_system=None,
        ),
    )
    batch = resolve_device_batch(
        ("SERIAL1",),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    assert batch.results[0].status is DeviceResolveStatus.CONFLICT


def test_managed_device_id_conflict() -> None:
    devices = FakeDevices()
    devices.by_serial["serial1"] = (_managed(device_id="md-1"),)
    devices.autopilot_serial["serial1"] = (
        LiveAutopilotDevice(
            id="ap",
            serial_number="SERIAL1",
            group_tag=None,
            azure_ad_device_id="entra-1",
            managed_device_id="other-md",
        ),
    )
    batch = resolve_device_batch(
        ("SERIAL1",),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    candidate = batch.results[0].candidates[0]
    assert candidate.has_identity_conflict
    assert not candidate_is_selectable(candidate)


def test_default_selection_single_resolved() -> None:
    devices = FakeDevices()
    devices.by_serial["s"] = (_managed(serial="S"),)
    batch = resolve_device_batch(
        ("S",),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    selected = default_selected_candidate_ids(batch)
    assert len(selected) == 1


def test_multiple_not_auto_selected() -> None:
    devices = FakeDevices()
    devices.by_upn["u@x.com"] = (
        _managed(device_id="1", serial="S1"),
        _managed(device_id="2", serial="S2"),
    )
    batch = resolve_device_batch(
        ("u@x.com",),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    assert default_selected_candidate_ids(batch) == frozenset()


def test_duplicate_inputs_share_lookup() -> None:
    devices = FakeDevices()
    devices.by_serial["x"] = (_managed(),)
    calls = 0
    original = devices.find_managed_by_serial

    def counting(serial: str):
        nonlocal calls
        calls += 1
        return original(serial)

    devices.find_managed_by_serial = counting  # type: ignore[method-assign]
    batch = resolve_device_batch(
        ("X", "x", "X"),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
        max_workers=4,
    )
    assert calls == 1
    assert len(batch.results) == 3
    ids = [
        batch.results[index].candidates[0].candidate_id for index in range(3)
    ]
    assert len(set(ids)) == 3


def test_duplicate_row_selection_independence() -> None:
    devices = FakeDevices()
    devices.by_serial["x"] = (_managed(serial="SERIAL1"),)
    batch = resolve_device_batch(
        ("X", "x"),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    flat = flatten_batch(batch)
    first_id = flat[0].candidate.candidate_id
    mapping = format_input_serial_mapping(flat, frozenset({first_id}))
    assert mapping == "X\tSERIAL1"
    serials = format_selected_serials(flat, frozenset({first_id}))
    assert serials == "SERIAL1"


def test_duplicate_mapping_two_rows_selected() -> None:
    devices = FakeDevices()
    devices.by_serial["x"] = (_managed(serial="SERIAL1"),)
    batch = resolve_device_batch(
        ("X", "x", "X"),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    flat = flatten_batch(batch)
    selected = frozenset(
        {flat[0].candidate.candidate_id, flat[2].candidate.candidate_id}
    )
    mapping = format_input_serial_mapping(flat, selected)
    assert mapping.splitlines() == ["X\tSERIAL1", "X\tSERIAL1"]


def test_select_all_serial_bearing_independent_ids() -> None:
    devices = FakeDevices()
    devices.by_serial["x"] = (_managed(serial="SERIAL1"),)
    batch = resolve_device_batch(
        ("X", "x", "X"),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    flat = flatten_batch(batch)
    all_ids = frozenset(row.candidate.candidate_id for row in flat)
    assert len(all_ids) == 3
    serials = format_selected_serials(flat, all_ids)
    assert serials.splitlines() == ["SERIAL1", "SERIAL1", "SERIAL1"]


def test_intune_resolved_entra_network_partial() -> None:
    devices = FakeDevices()
    devices.by_serial["serial1"] = (_managed(),)
    devices.find_directory_by_device_id = MagicMock(  # type: ignore[method-assign]
        side_effect=GraphNetworkError(GraphErrorDetails(None, "network", "offline"))
    )
    batch = resolve_device_batch(
        ("SERIAL1",),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    result = batch.results[0]
    assert result.status is DeviceResolveStatus.PARTIAL
    assert result.candidates[0].correlation_warnings
    assert candidate_is_selectable(result.candidates[0])


def test_intune_resolved_entra_permission_partial() -> None:
    devices = FakeDevices()
    devices.by_serial["serial1"] = (_managed(),)
    devices.find_directory_by_device_id = MagicMock(  # type: ignore[method-assign]
        side_effect=GraphPermissionError(
            GraphErrorDetails(403, "Authorization_RequestDenied", "denied")
        )
    )
    batch = resolve_device_batch(
        ("SERIAL1",),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    assert batch.results[0].status is DeviceResolveStatus.PARTIAL


def test_intune_resolved_autopilot_request_partial() -> None:
    devices = FakeDevices()
    devices.by_serial["serial1"] = (_managed(),)
    devices.find_autopilot_by_serial = MagicMock(  # type: ignore[method-assign]
        side_effect=GraphRequestError(
            GraphErrorDetails(400, "BadRequest", "filter not supported")
        )
    )
    batch = resolve_device_batch(
        ("SERIAL1",),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    assert batch.results[0].status is DeviceResolveStatus.PARTIAL
    assert "Autopilot correlation unavailable" in batch.results[0].candidates[0].correlation_warnings[0]


def test_autopilot_error_after_intune_serial_miss_continues_name_lookup() -> None:
    devices = FakeDevices()
    devices.by_name["laptop"] = (_managed(name="LAPTOP"),)

    def autopilot_fail(serial: str):
        raise GraphRequestError(
            GraphErrorDetails(400, "BadRequest", "autopilot failed")
        )

    devices.find_autopilot_by_serial = autopilot_fail  # type: ignore[method-assign]
    batch = resolve_device_batch(
        ("LAPTOP",),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    result = batch.results[0]
    assert result.status is DeviceResolveStatus.PARTIAL
    assert result.candidates[0].device_name == "LAPTOP"
    assert candidate_is_selectable(result.candidates[0])


def test_autopilot_error_does_not_block_managed_name_lookup() -> None:
    devices = FakeDevices()
    devices.by_managed["laptop-m"] = (_managed(managed_name="LAPTOP-M"),)

    def autopilot_fail(serial: str):
        raise GraphRequestError(
            GraphErrorDetails(400, "BadRequest", "autopilot failed")
        )

    devices.find_autopilot_by_serial = autopilot_fail  # type: ignore[method-assign]
    batch = resolve_device_batch(
        ("LAPTOP-M",),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    result = batch.results[0]
    assert result.status is DeviceResolveStatus.PARTIAL
    assert result.candidates[0].managed_device_name == "LAPTOP-M"


def test_primary_intune_serial_graph_error() -> None:
    devices = MagicMock()
    devices.find_managed_by_serial.side_effect = GraphRequestError(
        GraphErrorDetails(500, "ServiceUnavailable", "intune down")
    )
    batch = resolve_device_batch(
        ("SERIAL1",),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    assert batch.results[0].status is DeviceResolveStatus.ERROR
    assert batch.results[0].message


def test_primary_error_not_not_found() -> None:
    devices = MagicMock()
    devices.find_managed_by_serial.side_effect = GraphNetworkError(
        GraphErrorDetails(None, "network", "offline")
    )
    batch = resolve_device_batch(
        ("SERIAL1",),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
    )
    assert batch.results[0].status is DeviceResolveStatus.ERROR


def test_progress_reaches_row_count() -> None:
    devices = FakeDevices()
    devices.by_serial["a"] = (_managed(),)
    devices.by_name["b"] = (_managed(),)
    progress: list[tuple[int, int]] = []

    def report(done: int, total: int) -> None:
        progress.append((done, total))

    resolve_device_batch(
        ("A", "B"),
        devices,
        _session(*_ALL),
        tenant_id="t",
        graph_generation=1,
        progress=report,
    )
    assert progress[-1] == (2, 2)


def test_name_lookup_requires_intune() -> None:
    batch = resolve_device_batch(
        ("LAPTOP",),
        FakeDevices(),
        _session(GraphCapability.AUTOPILOT_DEVICES_READ),
        tenant_id="t",
        graph_generation=1,
    )
    assert batch.results[0].status is DeviceResolveStatus.ERROR
