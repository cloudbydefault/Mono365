"""Small schema adapters that isolate repositories from CSV header variants."""

from __future__ import annotations

from collections.abc import Iterable, Mapping


def value(row: Mapping[str, str], aliases: Iterable[str]) -> str | None:
    """Return the first non-empty value matching a case-insensitive alias."""

    indexed = {key.casefold(): raw.strip() for key, raw in row.items()}
    for alias in aliases:
        candidate = indexed.get(alias.casefold())
        if candidate:
            return candidate
    return None


def boolean_value(
    row: Mapping[str, str],
    aliases: Iterable[str],
) -> bool | None:
    raw = value(row, aliases)
    if raw is None:
        return None
    normalized = raw.casefold()
    if normalized in {"true", "yes", "1", "enabled"}:
        return True
    if normalized in {"false", "no", "0", "disabled"}:
        return False
    return None


def normalize_identifier(raw: str | None) -> str | None:
    if raw is None:
        return None
    normalized = raw.strip().casefold()
    return normalized or None


USER_OBJECT_ID = ("Id", "ObjectId", "UserId", "User ID")
USER_DISPLAY_NAME = ("DisplayName", "Display Name", "UserDisplayName")
USER_UPN = ("UserPrincipalName", "UPN", "User Principal Name")
USER_MAIL = ("Mail", "Email", "EmailAddress", "PrimarySmtpAddress")
USER_ENABLED = ("AccountEnabled", "Account Enabled", "Enabled")
USER_TYPE = ("UserType", "User Type")
USER_DEPARTMENT = ("Department",)
USER_JOB_TITLE = ("JobTitle", "Job Title")
USER_MANAGER = ("Manager", "ManagerDisplayName", "ManagerUPN")
USER_CREATED = ("CreatedDateTime", "Created Date Time", "Created")
USER_ACTIVITY = (
    "LastActivityDate",
    "Last Activity Date",
    "LastSignInDateTime",
    "Last Sign-in",
    "LastInteractiveSignInDateTime",
    "LastNonInteractiveSignInDateTime",
    "LastSuccessfulSignInDateTime",
)

DEVICE_NAME = ("DeviceName", "Device Name", "DisplayName", "ManagedDeviceName")
DEVICE_SERIAL = ("SerialNumber", "Serial Number", "DeviceSerialNumber")
DEVICE_INTUNE_ID = ("ManagedDeviceId", "IntuneDeviceId", "Id", "DeviceId")
DEVICE_ENTRA_ID = (
    "AzureADDeviceId",
    "AzureAdDeviceId",
    "EntraDeviceId",
    "Azure AD Device ID",
)
DEVICE_AUTOPILOT_ID = (
    "AutopilotObjectId",
    "AutopilotDeviceId",
    "WindowsAutopilotDeviceIdentityId",
)
DEVICE_UPN = (
    "UserPrincipalName",
    "PrimaryUserUPN",
    "Primary User UPN",
    "AssociatedUser",
    "EmailAddress",
)
DEVICE_PLATFORM = ("Platform", "DeviceType", "ManagementAgent")
DEVICE_OS = ("OperatingSystem", "OS", "OSVersion", "Operating System")
DEVICE_COMPLIANCE = ("ComplianceState", "Compliance", "Compliance State")
DEVICE_OWNERSHIP = (
    "ManagedDeviceOwnerType",
    "OwnerType",
    "Ownership",
    "Owner Type",
)
DEVICE_LAST_SYNC = (
    "LastSyncDateTime",
    "LastContactedDateTime",
    "Last Sync",
    "LastContact",
)
