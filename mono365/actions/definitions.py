"""Built-in v0.5 action definitions."""

from __future__ import annotations

from mono365.actions.models import ActionDefinition, RiskLevel
from mono365.actions.registry import ActionRegistry
from mono365.graph.capabilities import GraphCapability, scope_for

ACTION_REVOKE_SESSIONS = "identity.revoke_sessions"
ACTION_DISABLE_USERS = "identity.disable_users"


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
    return registry
