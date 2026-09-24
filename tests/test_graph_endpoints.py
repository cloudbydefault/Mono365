from mono365.graph.capabilities import GraphCapability
from mono365.graph.devices import GraphDevices


class RecordingClient:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def get(self, path, **kwargs):
        self.calls.append((path, kwargs))
        return self.payload


def test_directory_device_uses_device_id_filter_not_object_id_get() -> None:
    client = RecordingClient(
        {"value": [{"id": "object-id", "deviceId": "snapshot-device-id"}]}
    )

    devices = GraphDevices(client).find_directory_by_device_id(
        "snapshot-device-id"
    )

    assert devices[0].id == "object-id"
    assert client.calls[0][0] == "/devices"
    assert (
        client.calls[0][1]["params"]["$filter"]
        == "deviceId eq 'snapshot-device-id'"
    )
    assert (
        client.calls[0][1]["capability"]
        is GraphCapability.ENTRA_DEVICES_READ
    )


def test_managed_and_autopilot_ids_use_direct_service_endpoints() -> None:
    managed_client = RecordingClient({"id": "managed-1"})
    autopilot_client = RecordingClient({"id": "auto-1"})

    GraphDevices(managed_client).get_managed("managed-1")
    GraphDevices(autopilot_client).get_autopilot("auto-1")

    assert (
        managed_client.calls[0][0]
        == "/deviceManagement/managedDevices/managed-1"
    )
    assert (
        autopilot_client.calls[0][0]
        == "/deviceManagement/windowsAutopilotDeviceIdentities/auto-1"
    )
