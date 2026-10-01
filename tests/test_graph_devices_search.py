"""Graph device search readers for Resolve Devices."""

from urllib.parse import unquote

from unittest.mock import patch

from mono365.graph.capabilities import GraphCapability
from mono365.graph.devices import GraphDevices
from mono365.graph.models import LiveAutopilotDevice, LiveManagedDevice


class RecordingClient:
    def __init__(self, payload):
        self.payload = payload
        self.calls: list = []

    def get(self, path, **kwargs):
        self.calls.append((path, kwargs))
        return self.payload


def _managed_row(**fields) -> dict:
    base = {
        "id": "md-1",
        "deviceName": "LAPTOP",
        "managedDeviceName": "LAPTOP-M",
        "serialNumber": "SN1",
        "userPrincipalName": "u@x.com",
        "azureADDeviceId": "entra-dev-1",
        "operatingSystem": "Windows",
        "osVersion": "11",
        "complianceState": "compliant",
        "managedDeviceOwnerType": "company",
        "lastSyncDateTime": "2026-01-01",
        "model": "ThinkPad",
        "manufacturer": "Lenovo",
    }
    base.update(fields)
    return base


def test_managed_serial_exact_filter_and_local_match() -> None:
    client = RecordingClient({})
    devices = GraphDevices(client)
    row = _managed_row(serialNumber="ABC123")
    with patch(
        "mono365.graph.devices.fetch_collection_pages",
        return_value=((row,), True),
    ) as fetch:
        matches = devices.find_managed_by_serial("abc123")
    assert len(matches) == 1
    assert matches[0].serial_number == "ABC123"
    filter_arg = unquote(fetch.call_args[0][1])
    assert "serialNumber eq 'abc123'" in filter_arg
    assert matches[0].managed_device_name == "LAPTOP-M"
    assert matches[0].os_version == "11"


def test_managed_serial_odata_apostrophe_escaped() -> None:
    client = RecordingClient({})
    devices = GraphDevices(client)
    with patch(
        "mono365.graph.devices.fetch_collection_pages",
        return_value=((), True),
    ) as fetch:
        devices.find_managed_by_serial("O'Brien")
    filter_arg = unquote(fetch.call_args[0][1])
    assert "O''Brien" in filter_arg


def test_managed_device_name_filter() -> None:
    client = RecordingClient({})
    devices = GraphDevices(client)
    row = _managed_row(deviceName="MY-PC", serialNumber="S1")
    with patch(
        "mono365.graph.devices.fetch_collection_pages",
        return_value=((row,), True),
    ) as fetch:
        matches = devices.find_managed_by_device_name("my-pc")
    assert len(matches) == 1
    assert "deviceName eq 'my-pc'" in unquote(fetch.call_args[0][1])


def test_managed_managed_name_filter() -> None:
    client = RecordingClient({})
    devices = GraphDevices(client)
    row = _managed_row(managedDeviceName="M-NAME")
    with patch(
        "mono365.graph.devices.fetch_collection_pages",
        return_value=((row,), True),
    ):
        matches = devices.find_managed_by_managed_name("M-NAME")
    assert matches[0].managed_device_name == "M-NAME"


def test_managed_upn_filter() -> None:
    client = RecordingClient({})
    devices = GraphDevices(client)
    row = _managed_row(userPrincipalName="user@contoso.com")
    with patch(
        "mono365.graph.devices.fetch_collection_pages",
        return_value=((row,), True),
    ) as fetch:
        devices.find_managed_by_upn("user@contoso.com")
    assert "userPrincipalName eq" in unquote(fetch.call_args[0][1])


def test_managed_pagination_incomplete_raises() -> None:
    client = RecordingClient({})
    devices = GraphDevices(client)
    with patch(
        "mono365.graph.devices.fetch_collection_pages",
        return_value=((), False),
    ):
        try:
            devices.find_managed_by_serial("X")
        except Exception as exc:
            assert "Incomplete" in type(exc).__name__
        else:
            raise AssertionError("expected incomplete query")


def test_managed_search_uses_collection_not_enumerate_all() -> None:
    client = RecordingClient({})
    devices = GraphDevices(client)
    with patch(
        "mono365.graph.devices.fetch_collection_pages",
        return_value=((), True),
    ) as fetch:
        devices.find_managed_by_serial("Z")
    path = fetch.call_args[0][1]
    assert path.startswith("/deviceManagement/managedDevices?$filter=")
    assert fetch.call_args[1]["capability"] is GraphCapability.INTUNE_MANAGED_DEVICES_READ


def test_autopilot_serial_exact_local_filter() -> None:
    client = RecordingClient({})
    devices = GraphDevices(client)
    rows = (
        {"id": "a1", "serialNumber": "SN-OK", "groupTag": "t"},
        {"id": "a2", "serialNumber": "SN-OTHER"},
    )
    with patch(
        "mono365.graph.devices.fetch_collection_pages",
        return_value=(rows, True),
    ):
        matches = devices.find_autopilot_by_serial("sn-ok")
    assert len(matches) == 1
    assert matches[0].id == "a1"


def test_autopilot_fields_parsed() -> None:
    client = RecordingClient({})
    devices = GraphDevices(client)
    row = {
        "id": "ap-1",
        "serialNumber": "S",
        "groupTag": "tag",
        "azureActiveDirectoryDeviceId": "d1",
        "managedDeviceId": "md-9",
        "displayName": "AP-NAME",
        "userPrincipalName": "u@x.com",
        "manufacturer": "Dell",
        "model": "Latitude",
        "enrollmentState": "enrolled",
    }
    with patch(
        "mono365.graph.devices.fetch_collection_pages",
        return_value=((row,), True),
    ):
        matches = devices.find_autopilot_by_serial("S")
    assert matches[0].managed_device_id == "md-9"
    assert matches[0].enrollment_state == "enrolled"


def test_list_autopilot_devices_endpoint_and_capability() -> None:
    client = RecordingClient({})
    devices = GraphDevices(client)
    row = {
        "id": "ap-1",
        "serialNumber": "S",
        "groupTag": "t",
        "userPrincipalName": "u@x.com",
        "addressableUserName": "User Label",
        "lastContactedDateTime": "2026-01-02T00:00:00Z",
    }
    with patch(
        "mono365.graph.devices.fetch_collection_pages",
        return_value=((row,), True),
    ) as fetch:
        result = devices.list_autopilot_devices()
    path = fetch.call_args[0][1]
    assert path.startswith("/deviceManagement/windowsAutopilotDeviceIdentities")
    assert "$select=" in path
    assert "$top=100" in path
    assert fetch.call_args[1]["capability"] is GraphCapability.AUTOPILOT_DEVICES_READ
    assert len(result) == 1
    assert result[0].user_principal_name == "u@x.com"
    assert result[0].addressable_user_name == "User Label"
    assert result[0].last_contacted_date_time == "2026-01-02T00:00:00Z"


def test_list_autopilot_incomplete_raises() -> None:
    client = RecordingClient({})
    devices = GraphDevices(client)
    with patch(
        "mono365.graph.devices.fetch_collection_pages",
        return_value=((), False),
    ):
        try:
            devices.list_autopilot_devices()
        except Exception as exc:
            assert "Incomplete" in type(exc).__name__
        else:
            raise AssertionError("expected incomplete query")


def test_list_managed_devices_endpoint_and_new_fields() -> None:
    client = RecordingClient({})
    devices = GraphDevices(client)
    row = _managed_row(
        enrolledDateTime="2026-01-01T00:00:00Z",
        managementState="managed",
        managementAgent="mdm",
        deviceEnrollmentType="windowsAzureADJoin",
        azureADRegistered=True,
        userId="user-1",
    )
    with patch(
        "mono365.graph.devices.fetch_collection_pages",
        return_value=((row,), True),
    ) as fetch:
        result = devices.list_managed_devices()
    path = fetch.call_args[0][1]
    assert path.startswith("/deviceManagement/managedDevices")
    assert "$top=100" in path
    assert fetch.call_args[1]["capability"] is GraphCapability.INTUNE_MANAGED_DEVICES_READ
    assert result[0].enrolled_date_time == "2026-01-01T00:00:00Z"
    assert result[0].management_state == "managed"
    assert result[0].device_enrollment_type == "windowsAzureADJoin"
    assert result[0].azure_ad_registered is True
    assert result[0].user_id == "user-1"


def test_list_managed_incomplete_raises() -> None:
    client = RecordingClient({})
    devices = GraphDevices(client)
    with patch(
        "mono365.graph.devices.fetch_collection_pages",
        return_value=((), False),
    ):
        try:
            devices.list_managed_devices()
        except Exception as exc:
            assert "Incomplete" in type(exc).__name__
        else:
            raise AssertionError("expected incomplete query")


def test_get_managed_and_autopilot_still_work() -> None:
    managed_client = RecordingClient(_managed_row(id="managed-1"))
    autopilot_client = RecordingClient(
        {"id": "auto-1", "serialNumber": "S", "groupTag": "g"}
    )
    managed = GraphDevices(managed_client).get_managed("managed-1")
    autopilot = GraphDevices(autopilot_client).get_autopilot("auto-1")
    assert managed.id == "managed-1"
    assert managed.model == "ThinkPad"
    assert autopilot.id == "auto-1"
