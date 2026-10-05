"""Read-only directory, Intune, and Autopilot endpoint adapters."""

from __future__ import annotations

from urllib.parse import quote

from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.collection_pages import fetch_collection_pages
from mono365.graph.models import (
    LiveAutopilotDevice,
    LiveDirectoryDevice,
    LiveManagedDevice,
)

_MANAGED_SELECT = (
    "id,deviceName,managedDeviceName,azureADDeviceId,serialNumber,"
    "userPrincipalName,operatingSystem,osVersion,complianceState,"
    "managedDeviceOwnerType,lastSyncDateTime,enrolledDateTime,"
    "managementState,managementAgent,deviceEnrollmentType,"
    "azureADRegistered,userId,model,manufacturer"
)

_AUTOPILOT_SELECT = (
    "id,serialNumber,groupTag,azureActiveDirectoryDeviceId,managedDeviceId,"
    "displayName,userPrincipalName,manufacturer,model,enrollmentState,"
    "addressableUserName,lastContactedDateTime"
)


class GraphDevices:
    def __init__(self, client: GraphClient) -> None:
        self._client = client

    def find_directory_by_device_id(
        self,
        device_id: str,
    ) -> tuple[LiveDirectoryDevice, ...]:
        escaped = _escape_odata_literal(device_id)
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

    def find_managed_by_serial(self, serial: str) -> tuple[LiveManagedDevice, ...]:
        needle = serial.strip()
        rows, complete = self._fetch_managed_filtered(
            f"serialNumber eq '{_escape_odata_literal(needle)}'"
        )
        if not complete:
            raise _IncompleteManagedQuery()
        return _exact_managed_matches(rows, "serial_number", needle)

    def find_managed_by_device_name(
        self,
        device_name: str,
    ) -> tuple[LiveManagedDevice, ...]:
        needle = device_name.strip()
        rows, complete = self._fetch_managed_filtered(
            f"deviceName eq '{_escape_odata_literal(needle)}'"
        )
        if not complete:
            raise _IncompleteManagedQuery()
        return _exact_managed_matches(rows, "device_name", needle)

    def find_managed_by_managed_name(
        self,
        managed_name: str,
    ) -> tuple[LiveManagedDevice, ...]:
        needle = managed_name.strip()
        rows, complete = self._fetch_managed_filtered(
            f"managedDeviceName eq '{_escape_odata_literal(needle)}'"
        )
        if not complete:
            raise _IncompleteManagedQuery()
        return _exact_managed_matches(rows, "managed_device_name", needle)

    def find_managed_by_upn(self, upn: str) -> tuple[LiveManagedDevice, ...]:
        needle = upn.strip()
        rows, complete = self._fetch_managed_filtered(
            f"userPrincipalName eq '{_escape_odata_literal(needle)}'"
        )
        if not complete:
            raise _IncompleteManagedQuery()
        return _exact_managed_matches(rows, "user_principal_name", needle)

    def search_managed(
        self,
        query: str,
        *,
        limit: int = 25,
    ) -> tuple[LiveManagedDevice, ...]:
        """Read-only Intune inventory search by name, serial, model, or UPN."""

        needle = query.strip()
        if not needle:
            return ()
        cap = max(1, min(limit, 50))
        seen: dict[str, LiveManagedDevice] = {}

        for finder in (
            self.find_managed_by_serial,
            self.find_managed_by_device_name,
            self.find_managed_by_upn,
        ):
            try:
                for device in finder(needle):
                    seen[device.id] = device
            except IncompleteManagedQuery:
                continue
            if len(seen) >= cap:
                return tuple(list(seen.values())[:cap])

        escaped = _escape_odata_literal(needle)
        for expr in (
            f"startsWith(deviceName,'{escaped}')",
            f"startsWith(serialNumber,'{escaped}')",
            f"startsWith(model,'{escaped}')",
            f"startsWith(userPrincipalName,'{escaped}')",
        ):
            rows, _complete = self._fetch_managed_filtered(expr)
            for device in rows:
                seen[device.id] = device
                if len(seen) >= cap:
                    return tuple(list(seen.values())[:cap])
        return tuple(list(seen.values())[:cap])

    def find_autopilot_by_serial(
        self,
        serial: str,
    ) -> tuple[LiveAutopilotDevice, ...]:
        needle = serial.strip()
        escaped = _escape_odata_literal(needle)
        path = (
            "/deviceManagement/windowsAutopilotDeviceIdentities"
            f"?$filter=serialNumber eq '{escaped}'"
            f"&$select={_AUTOPILOT_SELECT}"
        )
        rows, complete = fetch_collection_pages(
            self._client,
            path,
            capability=GraphCapability.AUTOPILOT_DEVICES_READ,
        )
        if not complete:
            raise _IncompleteAutopilotQuery()
        matches: list[LiveAutopilotDevice] = []
        for row in rows:
            device = _autopilot(row)
            if _equal_text(device.serial_number, needle):
                matches.append(device)
        return tuple(matches)

    def get_managed(self, managed_device_id: str) -> LiveManagedDevice:
        payload = self._client.get(
            f"/deviceManagement/managedDevices/{quote(managed_device_id, safe='')}",
            capability=GraphCapability.INTUNE_MANAGED_DEVICES_READ,
            params={"$select": _MANAGED_SELECT},
        )
        return _managed(payload)

    def list_managed_devices(self) -> tuple[LiveManagedDevice, ...]:
        path = (
            "/deviceManagement/managedDevices"
            f"?$select={_MANAGED_SELECT}&$top=100"
        )
        rows, complete = fetch_collection_pages(
            self._client,
            path,
            capability=GraphCapability.INTUNE_MANAGED_DEVICES_READ,
        )
        if not complete:
            raise IncompleteManagedQuery()
        return tuple(_managed(row) for row in rows)

    def list_autopilot_devices(self) -> tuple[LiveAutopilotDevice, ...]:
        path = (
            "/deviceManagement/windowsAutopilotDeviceIdentities"
            f"?$select={_AUTOPILOT_SELECT}&$top=100"
        )
        rows, complete = fetch_collection_pages(
            self._client,
            path,
            capability=GraphCapability.AUTOPILOT_DEVICES_READ,
        )
        if not complete:
            raise _IncompleteAutopilotQuery()
        return tuple(_autopilot(row) for row in rows)

    def get_autopilot(self, autopilot_id: str) -> LiveAutopilotDevice:
        payload = self._client.get(
            "/deviceManagement/windowsAutopilotDeviceIdentities/"
            f"{quote(autopilot_id, safe='')}",
            capability=GraphCapability.AUTOPILOT_DEVICES_READ,
            params={"$select": _AUTOPILOT_SELECT},
        )
        return _autopilot(payload)

    def _fetch_managed_filtered(
        self,
        filter_expr: str,
    ) -> tuple[tuple[LiveManagedDevice, ...], bool]:
        path = (
            "/deviceManagement/managedDevices"
            f"?$filter={quote(filter_expr, safe='')}"
            f"&$select={_MANAGED_SELECT}"
        )
        rows, complete = fetch_collection_pages(
            self._client,
            path,
            capability=GraphCapability.INTUNE_MANAGED_DEVICES_READ,
        )
        devices = tuple(_managed(row) for row in rows)
        return devices, complete


class IncompleteManagedQuery(Exception):
    """Managed device collection pagination did not complete."""


_IncompleteManagedQuery = IncompleteManagedQuery


class IncompleteAutopilotQuery(Exception):
    """Autopilot collection pagination did not complete."""


_IncompleteAutopilotQuery = IncompleteAutopilotQuery


def _escape_odata_literal(value: str) -> str:
    return value.replace("'", "''")


def _exact_managed_matches(
    devices: tuple[LiveManagedDevice, ...],
    field: str,
    needle: str,
) -> tuple[LiveManagedDevice, ...]:
    matches: list[LiveManagedDevice] = []
    for device in devices:
        current = getattr(device, field)
        if _equal_text(current, needle):
            matches.append(device)
    return tuple(matches)


def _equal_text(left: str | None, right: str) -> bool:
    if not left:
        return False
    return left.strip().casefold() == right.strip().casefold()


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
        managed_device_name=_text(payload.get("managedDeviceName")),
        model=_text(payload.get("model")),
        manufacturer=_text(payload.get("manufacturer")),
        os_version=_text(payload.get("osVersion")),
        enrolled_date_time=_text(payload.get("enrolledDateTime")),
        management_state=_text(payload.get("managementState")),
        management_agent=_text(payload.get("managementAgent")),
        device_enrollment_type=_text(payload.get("deviceEnrollmentType")),
        azure_ad_registered=_optional_bool(payload.get("azureADRegistered")),
        user_id=_text(payload.get("userId")),
    )


def _autopilot(payload: dict[str, object]) -> LiveAutopilotDevice:
    return LiveAutopilotDevice(
        id=_required_id(payload),
        serial_number=_text(payload.get("serialNumber")),
        group_tag=_text(payload.get("groupTag")),
        azure_ad_device_id=_text(
            payload.get("azureActiveDirectoryDeviceId")
        ),
        managed_device_id=_text(payload.get("managedDeviceId")),
        display_name=_text(payload.get("displayName")),
        user_principal_name=_text(payload.get("userPrincipalName")),
        manufacturer=_text(payload.get("manufacturer")),
        model=_text(payload.get("model")),
        enrollment_state=_text(payload.get("enrollmentState")),
        addressable_user_name=_text(payload.get("addressableUserName")),
        last_contacted_date_time=_text(payload.get("lastContactedDateTime")),
    )


def _required_id(payload: dict[str, object]) -> str:
    value = payload.get("id")
    if not isinstance(value, str) or not value:
        raise ValueError("Graph device response is missing id")
    return value


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _optional_bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None
