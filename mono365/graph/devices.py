"""Read-only directory, Intune, and Autopilot endpoint adapters."""

from __future__ import annotations

from urllib.parse import quote

from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.models import (
    LiveAutopilotDevice,
    LiveDirectoryDevice,
    LiveManagedDevice,
)


class GraphDevices:
    def __init__(self, client: GraphClient) -> None:
        self._client = client

    def find_directory_by_device_id(
        self,
        device_id: str,
    ) -> tuple[LiveDirectoryDevice, ...]:
        escaped = device_id.replace("'", "''")
        payload = self._client.get(
            "/devices",
            capability=GraphCapability.ENTRA_DEVICES_READ,
            params={
                "$filter": f"deviceId eq '{escaped}'",
                "$select": "id,deviceId,displayName,operatingSystem",
                "$top": "2",
            },
        )
        values = payload.get("value")
        if not isinstance(values, list):
            return ()
        return tuple(
            _directory(item) for item in values if isinstance(item, dict)
        )

    def get_managed(self, managed_device_id: str) -> LiveManagedDevice:
        payload = self._client.get(
            f"/deviceManagement/managedDevices/{quote(managed_device_id, safe='')}",
            capability=GraphCapability.INTUNE_MANAGED_DEVICES_READ,
            params={
                "$select": (
                    "id,deviceName,azureADDeviceId,serialNumber,userPrincipalName,"
                    "operatingSystem,complianceState,managedDeviceOwnerType,"
                    "lastSyncDateTime"
                )
            },
        )
        return _managed(payload)

    def get_autopilot(self, autopilot_id: str) -> LiveAutopilotDevice:
        payload = self._client.get(
            "/deviceManagement/windowsAutopilotDeviceIdentities/"
            f"{quote(autopilot_id, safe='')}",
            capability=GraphCapability.AUTOPILOT_DEVICES_READ,
            params={
                "$select": (
                    "id,serialNumber,groupTag,azureActiveDirectoryDeviceId"
                )
            },
        )
        return _autopilot(payload)


def _directory(payload: dict[str, object]) -> LiveDirectoryDevice:
    return LiveDirectoryDevice(
        id=_required_id(payload),
        device_id=_text(payload.get("deviceId")),
        display_name=_text(payload.get("displayName")),
        operating_system=_text(payload.get("operatingSystem")),
    )


def _managed(payload: dict[str, object]) -> LiveManagedDevice:
    return LiveManagedDevice(
        id=_required_id(payload),
        device_name=_text(payload.get("deviceName")),
        azure_ad_device_id=_text(payload.get("azureADDeviceId")),
        serial_number=_text(payload.get("serialNumber")),
        user_principal_name=_text(payload.get("userPrincipalName")),
        operating_system=_text(payload.get("operatingSystem")),
        compliance_state=_text(payload.get("complianceState")),
        owner_type=_text(payload.get("managedDeviceOwnerType")),
        last_sync=_text(payload.get("lastSyncDateTime")),
    )


def _autopilot(payload: dict[str, object]) -> LiveAutopilotDevice:
    return LiveAutopilotDevice(
        id=_required_id(payload),
        serial_number=_text(payload.get("serialNumber")),
        group_tag=_text(payload.get("groupTag")),
        azure_ad_device_id=_text(
            payload.get("azureActiveDirectoryDeviceId")
        ),
    )


def _required_id(payload: dict[str, object]) -> str:
    value = payload.get("id")
    if not isinstance(value, str) or not value:
        raise ValueError("Graph device response is missing id")
    return value


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None
