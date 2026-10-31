"""Built-in action definitions."""

from __future__ import annotations

from mono365.actions.models import ActionDefinition, RiskLevel
from mono365.actions.registry import ActionRegistry
from mono365.actions.offboarding_config import base_offboarding_capabilities
from mono365.graph.capabilities import GraphCapability, scope_for

ACTION_REVOKE_SESSIONS = "identity.revoke_sessions"
ACTION_DISABLE_USERS = "identity.disable_users"
ACTION_DELETE_USERS = "identity.delete_users"
ACTION_RESET_PASSWORD = "identity.reset_password"
ACTION_CREATE_TAP = "identity.create_tap"
ACTION_OFFBOARD_USERS = "identity.offboard_users"
ACTION_COPY_GROUP_MEMBERSHIPS = "access.copy_group_memberships"
ACTION_MANAGE_GROUP_MEMBERSHIPS = "access.manage_group_memberships"
ACTION_MANAGE_ACCESS_PACKAGES = "access.manage_access_packages"
ACTION_DEREGISTER_AUTOPILOT_DEVICES = "devices.autopilot_deregister"
ACTION_DELETE_INTUNE_DEVICES = "devices.intune_delete"
ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS = "exchange.shared_mailbox_permissions"
ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS = "exchange.distribution_list_permissions"
ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS = "exchange.distribution_list_members"

STUDIO_EXCHANGE_ACTION_IDS = frozenset(
    {
        ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
        ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS,
    }
)
STUDIO_DL_MEMBERSHIP_ACTION_IDS = frozenset(
    {
        ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS,
    }
)

DEVICE_ACTION_IDS = frozenset(
    {
        ACTION_DEREGISTER_AUTOPILOT_DEVICES,
        ACTION_DELETE_INTUNE_DEVICES,
    }
)


def required_scopes(*capabilities: GraphCapability) -> tuple[str, ...]:
    return tuple(scope_for(capability) for capability in capabilities)


def capabilities_for_action(action_id: str) -> frozenset[GraphCapability]:
    if action_id == ACTION_REVOKE_SESSIONS:
        return frozenset({GraphCapability.USER_REVOKE_SESSIONS})
    if action_id == ACTION_DISABLE_USERS:
        return frozenset(
            {
                GraphCapability.USER_ENABLE_DISABLE_ACCOUNT,
                GraphCapability.USERS_READ,
            }
        )
    if action_id == ACTION_DELETE_USERS:
        return frozenset(
            {
                GraphCapability.USER_DELETE,
                GraphCapability.USERS_READ,
                GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ,
                GraphCapability.ROLE_ELIGIBILITY_READ,
                GraphCapability.GROUP_MEMBERS_READ,
                GraphCapability.GROUPS_READ,
                GraphCapability.PRIVILEGED_GROUP_ELIGIBILITY_READ,
            }
        )
    if action_id == ACTION_RESET_PASSWORD:
        return frozenset({GraphCapability.USER_RESET_PASSWORD})
    if action_id == ACTION_CREATE_TAP:
        return frozenset({GraphCapability.USER_TAP_READWRITE})
    if action_id == ACTION_OFFBOARD_USERS:
        return base_offboarding_capabilities()
    if action_id == ACTION_COPY_GROUP_MEMBERSHIPS:
        return frozenset(
            {
                GraphCapability.USERS_READ,
                GraphCapability.GROUP_MEMBERS_READ,
                GraphCapability.GROUPS_READ,
                GraphCapability.GROUP_MEMBERS_READWRITE,
            }
        )
    if action_id == ACTION_MANAGE_GROUP_MEMBERSHIPS:
        return frozenset(
            {
                GraphCapability.USERS_READ,
                GraphCapability.GROUP_MEMBERS_READ,
                GraphCapability.GROUPS_READ,
                GraphCapability.GROUP_MEMBERS_READWRITE,
            }
        )
    if action_id == ACTION_MANAGE_ACCESS_PACKAGES:
        return frozenset(
            {
                GraphCapability.USERS_READ,
                GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE,
            }
        )
    if action_id == ACTION_DEREGISTER_AUTOPILOT_DEVICES:
        return frozenset(
            {
                GraphCapability.AUTOPILOT_DEVICES_READ,
                GraphCapability.AUTOPILOT_DEVICES_READWRITE,
                GraphCapability.INTUNE_MANAGED_DEVICES_READ,
            }
        )
    if action_id == ACTION_DELETE_INTUNE_DEVICES:
        return frozenset(
            {
                GraphCapability.INTUNE_MANAGED_DEVICES_READ,
                GraphCapability.MANAGED_DEVICES_READWRITE,
            }
        )
    if action_id == ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS:
        return frozenset({GraphCapability.USERS_READ})
    if action_id == ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS:
        return frozenset({GraphCapability.USERS_READ})
    if action_id == ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS:
        return frozenset({GraphCapability.USERS_READ})
    raise KeyError(f"Unknown action: {action_id}")


def build_default_registry() -> ActionRegistry:
    registry = ActionRegistry()
    registry.register(
        ActionDefinition(
            action_id=ACTION_REVOKE_SESSIONS,
            label="Revoke user sessions",
            target_type="user",
            required_graph_scopes=required_scopes(GraphCapability.USER_REVOKE_SESSIONS),
            risk_level=RiskLevel.SENSITIVE,
            supports_bulk=True,
            preview_required=True,
            supports_verification=True,
        )
    )
    registry.register(
        ActionDefinition(
            action_id=ACTION_DISABLE_USERS,
            label="Disable users",
            target_type="user",
            required_graph_scopes=required_scopes(
                GraphCapability.USER_ENABLE_DISABLE_ACCOUNT,
                GraphCapability.USERS_READ,
            ),
            risk_level=RiskLevel.SENSITIVE,
            supports_bulk=True,
            preview_required=True,
            supports_verification=True,
        )
    )
    registry.register(
        ActionDefinition(
            action_id=ACTION_DELETE_USERS,
            label="Delete users",
            target_type="user",
            required_graph_scopes=required_scopes(
                GraphCapability.USER_DELETE,
                GraphCapability.USERS_READ,
                GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ,
            ),
            risk_level=RiskLevel.DESTRUCTIVE,
            supports_bulk=True,
            preview_required=True,
            supports_verification=True,
        )
    )
    registry.register(
        ActionDefinition(
            action_id=ACTION_RESET_PASSWORD,
            label="Reset password",
            target_type="user",
            required_graph_scopes=required_scopes(GraphCapability.USER_RESET_PASSWORD),
            risk_level=RiskLevel.SENSITIVE,
            supports_bulk=True,
            preview_required=True,
            supports_verification=True,
        )
    )
    registry.register(
        ActionDefinition(
            action_id=ACTION_CREATE_TAP,
            label="Temporary Access Pass",
            target_type="user",
            required_graph_scopes=required_scopes(GraphCapability.USER_TAP_READWRITE),
            risk_level=RiskLevel.SENSITIVE,
            supports_bulk=True,
            preview_required=True,
            supports_verification=True,
        )
    )
    registry.register(
        ActionDefinition(
            action_id=ACTION_COPY_GROUP_MEMBERSHIPS,
            label="Copy group memberships",
            target_type="user",
            required_graph_scopes=required_scopes(
                GraphCapability.USERS_READ,
                GraphCapability.GROUP_MEMBERS_READ,
                GraphCapability.GROUPS_READ,
                GraphCapability.GROUP_MEMBERS_READWRITE,
            ),
            risk_level=RiskLevel.SENSITIVE,
            supports_bulk=False,
            preview_required=True,
            supports_verification=True,
        )
    )
    registry.register(
        ActionDefinition(
            action_id=ACTION_MANAGE_GROUP_MEMBERSHIPS,
            label="Manage group memberships",
            target_type="user",
            required_graph_scopes=required_scopes(
                GraphCapability.USERS_READ,
                GraphCapability.GROUP_MEMBERS_READ,
                GraphCapability.GROUPS_READ,
                GraphCapability.GROUP_MEMBERS_READWRITE,
            ),
            risk_level=RiskLevel.SENSITIVE,
            supports_bulk=True,
            preview_required=True,
            supports_verification=True,
        )
    )
    registry.register(
        ActionDefinition(
            action_id=ACTION_MANAGE_ACCESS_PACKAGES,
            label="Manage access packages",
            target_type="user",
            required_graph_scopes=required_scopes(
                GraphCapability.USERS_READ,
                GraphCapability.ENTITLEMENT_MANAGEMENT_READWRITE,
            ),
            risk_level=RiskLevel.SENSITIVE,
            supports_bulk=True,
            preview_required=True,
            supports_verification=True,
        )
    )
    registry.register(
        ActionDefinition(
            action_id=ACTION_DEREGISTER_AUTOPILOT_DEVICES,
            label="Deregister Autopilot devices",
            target_type="device",
            required_graph_scopes=required_scopes(
                GraphCapability.AUTOPILOT_DEVICES_READ,
                GraphCapability.AUTOPILOT_DEVICES_READWRITE,
                GraphCapability.INTUNE_MANAGED_DEVICES_READ,
            ),
            risk_level=RiskLevel.DESTRUCTIVE,
            supports_bulk=True,
            preview_required=True,
            supports_verification=True,
        )
    )
    registry.register(
        ActionDefinition(
            action_id=ACTION_DELETE_INTUNE_DEVICES,
            label="Delete Intune managed devices",
            target_type="device",
            required_graph_scopes=required_scopes(
                GraphCapability.INTUNE_MANAGED_DEVICES_READ,
                GraphCapability.MANAGED_DEVICES_READWRITE,
            ),
            risk_level=RiskLevel.DESTRUCTIVE,
            supports_bulk=True,
            preview_required=True,
            supports_verification=True,
        )
    )
    registry.register(
        ActionDefinition(
            action_id=ACTION_MANAGE_SHARED_MAILBOX_PERMISSIONS,
            label="Manage shared mailbox permissions",
            target_type="exchange_permission",
            required_graph_scopes=required_scopes(GraphCapability.USERS_READ),
            risk_level=RiskLevel.SENSITIVE,
            supports_bulk=True,
            preview_required=True,
            supports_verification=True,
        )
    )
    registry.register(
        ActionDefinition(
            action_id=ACTION_MANAGE_DISTRIBUTION_LIST_PERMISSIONS,
            label="Manage distribution list permissions",
            target_type="exchange_permission",
            required_graph_scopes=required_scopes(GraphCapability.USERS_READ),
            risk_level=RiskLevel.SENSITIVE,
            supports_bulk=True,
            preview_required=True,
            supports_verification=True,
        )
    )
    registry.register(
        ActionDefinition(
            action_id=ACTION_MANAGE_DISTRIBUTION_LIST_MEMBERS,
            label="Manage distribution list members",
            target_type="exchange_group_membership",
            required_graph_scopes=required_scopes(GraphCapability.USERS_READ),
            risk_level=RiskLevel.SENSITIVE,
            supports_bulk=True,
            preview_required=True,
            supports_verification=True,
        )
    )
    registry.register(
        ActionDefinition(
            action_id=ACTION_OFFBOARD_USERS,
            label="Offboard users",
            target_type="user",
            required_graph_scopes=required_scopes(
                GraphCapability.USER_ENABLE_DISABLE_ACCOUNT,
                GraphCapability.USERS_READ,
                GraphCapability.USER_REVOKE_SESSIONS,
            ),
            risk_level=RiskLevel.DESTRUCTIVE,
            supports_bulk=True,
            preview_required=True,
            supports_verification=True,
        )
    )
    return registry
