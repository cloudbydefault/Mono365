"""Typed delegated permissions used by read-only Graph features."""

from __future__ import annotations

from enum import Enum


class GraphCapability(str, Enum):
    SIGN_IN = "sign_in"
    USERS_READ = "users_read"
    ENTRA_DEVICES_READ = "entra_devices_read"
    INTUNE_MANAGED_DEVICES_READ = "intune_managed_devices_read"
    AUTOPILOT_DEVICES_READ = "autopilot_devices_read"
    AUTOPILOT_DEVICES_READWRITE = "autopilot_devices_readwrite"
    MANAGED_DEVICES_READWRITE = "managed_devices_readwrite"
    USER_REVOKE_SESSIONS = "user_revoke_sessions"
    USER_ENABLE_DISABLE_ACCOUNT = "user_enable_disable_account"
    USER_DELETE = "user_delete"
    USER_RESET_PASSWORD = "user_reset_password"
    USER_TAP_READWRITE = "user_tap_readwrite"
    GROUP_MEMBERS_READ = "group_members_read"
    GROUPS_READ = "groups_read"
    GROUP_MEMBERS_READWRITE = "group_members_readwrite"
    LICENSE_ASSIGNMENT_READWRITE = "license_assignment_readwrite"
    USER_MANAGER_READWRITE = "user_manager_readwrite"
    APP_ROLE_ASSIGNMENT_READWRITE = "app_role_assignment_readwrite"
    ENTITLEMENT_MANAGEMENT_READ = "entitlement_management_read"
    ENTITLEMENT_MANAGEMENT_READWRITE = "entitlement_management_readwrite"
    DIRECTORY_ROLE_ASSIGNMENT_READ = "directory_role_assignment_read"
    DIRECTORY_ROLE_ASSIGNMENT_READWRITE = "directory_role_assignment_readwrite"
    ROLE_ELIGIBILITY_READ = "role_eligibility_read"
    ROLE_ELIGIBILITY_READWRITE = "role_eligibility_readwrite"
    PRIVILEGED_GROUP_ELIGIBILITY_READ = "privileged_group_eligibility_read"
    TEAMS_CHAT_MESSAGE_SEND = "teams_chat_message_send"
    TEAMS_CHAT_READ_BASIC = "teams_chat_read_basic"
    TEAMS_CHAT_READWRITE = "teams_chat_readwrite"


_SCOPES: dict[GraphCapability, str] = {
    GraphCapability.SIGN_IN: "User.Read",
    GraphCapability.USERS_READ: "User.Read.All",
    GraphCapability.ENTRA_DEVICES_READ: "Device.Read.All",
    GraphCapability.INTUNE_MANAGED_DEVICES_READ: (
        "DeviceManagementManagedDevices.Read.All"
    ),
    GraphCapability.AUTOPILOT_DEVICES_READ: (
        "DeviceManagementServiceConfig.Read.All"
    ),
    GraphCapability.AUTOPILOT_DEVICES_READWRITE: (
        "DeviceManagementServiceConfig.ReadWrite.All"
    ),
    GraphCapability.MANAGED_DEVICES_READWRITE: (
        "DeviceManagementManagedDevices.ReadWrite.All"
    ),
    GraphCapability.USER_REVOKE_SESSIONS: "User.RevokeSessions.All",
    GraphCapability.USER_ENABLE_DISABLE_ACCOUNT: "User.EnableDisableAccount.All",
    GraphCapability.USER_DELETE: "User.ReadWrite.All",
    GraphCapability.USER_RESET_PASSWORD: "UserAuthenticationMethod.ReadWrite.All",
    GraphCapability.USER_TAP_READWRITE: "UserAuthMethod-TAP.ReadWrite.All",
    GraphCapability.GROUP_MEMBERS_READ: "GroupMember.Read.All",
    GraphCapability.GROUPS_READ: "Group.Read.All",
    GraphCapability.GROUP_MEMBERS_READWRITE: "GroupMember.ReadWrite.All",
    GraphCapability.LICENSE_ASSIGNMENT_READWRITE: "LicenseAssignment.ReadWrite.All",
    GraphCapability.USER_MANAGER_READWRITE: "User.ReadWrite.All",
    GraphCapability.APP_ROLE_ASSIGNMENT_READWRITE: "AppRoleAssignment.ReadWrite.All",
    GraphCapability.ENTITLEMENT_MANAGEMENT_READ: "EntitlementManagement.Read.All",
    GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE: (
        "EntitlementManagement.ReadWrite.All"
    ),
    GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ: "RoleManagement.Read.Directory",
    GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE: (
        "RoleManagement.ReadWrite.Directory"
    ),
    GraphCapability.ROLE_ELIGIBILITY_READ: "RoleEligibilitySchedule.Read.Directory",
    GraphCapability.ROLE_ELIGIBILITY_READWRITE: (
        "RoleEligibilitySchedule.ReadWrite.Directory"
    ),
    GraphCapability.PRIVILEGED_GROUP_ELIGIBILITY_READ: (
        "PrivilegedEligibilitySchedule.Read.AzureADGroup"
    ),
    GraphCapability.TEAMS_CHAT_MESSAGE_SEND: "ChatMessage.Send",
    GraphCapability.TEAMS_CHAT_READ_BASIC: "Chat.ReadBasic",
    GraphCapability.TEAMS_CHAT_READWRITE: "Chat.ReadWrite",
}


BASELINE_CAPABILITIES = frozenset({GraphCapability.SIGN_IN})
OPTIONAL_VALIDATION_CAPABILITIES = frozenset(
    {
        GraphCapability.USERS_READ,
        GraphCapability.ENTRA_DEVICES_READ,
        GraphCapability.INTUNE_MANAGED_DEVICES_READ,
        GraphCapability.AUTOPILOT_DEVICES_READ,
    }
)
READ_ONLY_VALIDATION_CAPABILITIES = (
    BASELINE_CAPABILITIES | OPTIONAL_VALIDATION_CAPABILITIES
)
OPTIONAL_ACTION_CAPABILITIES = frozenset(
    {
        GraphCapability.USER_REVOKE_SESSIONS,
        GraphCapability.USER_ENABLE_DISABLE_ACCOUNT,
        GraphCapability.USER_RESET_PASSWORD,
        GraphCapability.USER_TAP_READWRITE,
        GraphCapability.AUTOPILOT_DEVICES_READWRITE,
        GraphCapability.MANAGED_DEVICES_READWRITE,
    }
)
OPTIONAL_OFFBOARDING_CAPABILITIES = frozenset(
    {
        GraphCapability.GROUP_MEMBERS_READ,
        GraphCapability.GROUPS_READ,
        GraphCapability.GROUP_MEMBERS_READWRITE,
        GraphCapability.LICENSE_ASSIGNMENT_READWRITE,
    }
)
OPTIONAL_ADVANCED_OFFBOARDING_CAPABILITIES = frozenset(
    {
        GraphCapability.USER_MANAGER_READWRITE,
        GraphCapability.APP_ROLE_ASSIGNMENT_READWRITE,
        GraphCapability.ENTITLEMENT_MANAGEMENT_READ,
        GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE,
        GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ,
        GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READWRITE,
        GraphCapability.ROLE_ELIGIBILITY_READ,
        GraphCapability.ROLE_ELIGIBILITY_READWRITE,
    }
)
OPTIONAL_DELETE_USERS_CAPABILITIES = frozenset(
    {
        GraphCapability.USER_DELETE,
        GraphCapability.PRIVILEGED_GROUP_ELIGIBILITY_READ,
    }
)
OPTIONAL_TEAMS_CAPABILITIES = frozenset(
    {
        GraphCapability.TEAMS_CHAT_MESSAGE_SEND,
        GraphCapability.TEAMS_CHAT_READ_BASIC,
    }
)
OPTIONAL_TEAMS_CLEANUP_CAPABILITIES = frozenset(
    {
        GraphCapability.TEAMS_CHAT_READWRITE,
    }
)
TEAMS_CHECKPOINT_CAPABILITIES = OPTIONAL_TEAMS_CAPABILITIES

_EXCLUDED_FROM_DEFAULT_DEPLOYMENT = (
    OPTIONAL_TEAMS_CAPABILITIES | OPTIONAL_TEAMS_CLEANUP_CAPABILITIES
)
DEPLOYMENT_CAPABILITIES = frozenset(
    capability
    for capability in GraphCapability
    if capability not in _EXCLUDED_FROM_DEFAULT_DEPLOYMENT
)


def scope_for(capability: GraphCapability) -> str:
    return _SCOPES[capability]


def all_mono365_graph_scopes() -> tuple[str, ...]:
    """Delegated Graph scopes for every registered Mono365 capability."""

    return tuple(_SCOPES[capability] for capability in GraphCapability)


def deployment_graph_scopes() -> tuple[str, ...]:
    """Desired Mono365 App Registration delegated permission set."""

    seen: set[str] = set()
    ordered: list[str] = []
    for capability in GraphCapability:
        if capability not in DEPLOYMENT_CAPABILITIES:
            continue
        scope = _SCOPES[capability]
        key = scope.casefold()
        if key in seen:
            continue
        seen.add(key)
        ordered.append(scope)
    return tuple(ordered)


def optional_teams_graph_scopes() -> tuple[str, ...]:
    """Optional Teams scopes — not part of default deployment registration."""

    return scopes_for(OPTIONAL_TEAMS_CAPABILITIES)


def optional_teams_cleanup_graph_scopes() -> tuple[str, ...]:
    """Optional Teams message cleanup scope — separate admin approval."""

    return scopes_for(OPTIONAL_TEAMS_CLEANUP_CAPABILITIES)


def scopes_for(capabilities: set[GraphCapability] | frozenset[GraphCapability]) -> tuple[str, ...]:
    return tuple(
        _SCOPES[capability]
        for capability in GraphCapability
        if capability in capabilities
    )


def missing_delegated_permissions_message(
    missing: frozenset[GraphCapability],
) -> str:
    if not missing:
        return "Required action permissions are not available."
    scope_names = sorted({scope_for(capability) for capability in missing})
    return (
        "Required action permissions are not available: "
        + ", ".join(scope_names)
    )


def capabilities_for_scopes(scopes: object) -> frozenset[GraphCapability]:
    if isinstance(scopes, str):
        granted = {scope.casefold() for scope in scopes.split()}
    elif isinstance(scopes, (list, tuple, set, frozenset)):
        granted = {str(scope).casefold() for scope in scopes}
    else:
        granted = set()
    return frozenset(
        capability
        for capability, scope in _SCOPES.items()
        if scope.casefold() in granted
    )
