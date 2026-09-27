"""Direct group membership classification for offboarding."""

from __future__ import annotations

from urllib.parse import quote

from mono365.actions.offboarding_inventory import (
    ExchangeGroupKind,
    GroupMembershipAction,
    GroupMembershipInventory,
)
from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient

_GROUP_METADATA_SELECT = (
    "id,displayName,groupTypes,membershipRule,membershipRuleProcessingState,"
    "isAssignableToRole,onPremisesSyncEnabled,mailEnabled,securityEnabled,mail"
)


def group_membership_id_select() -> str:
    return "id"


def group_metadata_select() -> str:
    return _GROUP_METADATA_SELECT


def classify_group(payload: dict[str, object]) -> GroupMembershipInventory:
    group_id = _text(payload.get("id")) or ""
    display_name = _text(payload.get("displayName")) or group_id or "—"
    if not group_id:
        return GroupMembershipInventory(
            group_id="",
            display_name=display_name,
            action=GroupMembershipAction.PROTECTED,
            protection_reason="Insufficient group metadata",
            status_label="Protected",
        )
    if payload.get("_metadata_verified") is False:
        return _protected(
            group_id,
            display_name,
            "Group metadata could not be verified.",
            "Protected",
        )
    rule = _text(payload.get("membershipRule"))
    if rule:
        return _protected(group_id, display_name, "Dynamic membership", "Dynamic")
    group_types = _group_types(payload.get("groupTypes"))
    if "DynamicMembership" in group_types:
        return _protected(group_id, display_name, "Dynamic membership", "Dynamic")
    if payload.get("isAssignableToRole") is True:
        return GroupMembershipInventory(
            group_id=group_id,
            display_name=display_name,
            action=GroupMembershipAction.PROTECTED,
            protection_reason="Role-assignable group",
            status_label="Role-assignable",
            is_role_assignable=True,
        )
    if payload.get("onPremisesSyncEnabled") is True:
        return _protected(group_id, display_name, "Managed from on-premises", "On-premises")
    mail_enabled = payload.get("mailEnabled")
    security_enabled = payload.get("securityEnabled")
    is_unified = "Unified" in group_types
    if mail_enabled is True and security_enabled is False and not is_unified:
        return _exchange_candidate(
            group_id,
            display_name,
            ExchangeGroupKind.DISTRIBUTION,
            "Distribution",
            payload,
        )
    if mail_enabled is True and security_enabled is True and not is_unified:
        return _exchange_candidate(
            group_id,
            display_name,
            ExchangeGroupKind.MAIL_ENABLED_SECURITY,
            "Mail-enabled security",
            payload,
        )
    if is_unified:
        return GroupMembershipInventory(
            group_id=group_id,
            display_name=display_name,
            action=GroupMembershipAction.REMOVABLE,
            status_label="Microsoft 365",
            is_role_assignable=False,
        )
    if security_enabled is True and mail_enabled is False:
        return GroupMembershipInventory(
            group_id=group_id,
            display_name=display_name,
            action=GroupMembershipAction.REMOVABLE,
            status_label="Static cloud security",
            is_role_assignable=False,
        )
    processing = _text(payload.get("membershipRuleProcessingState"))
    if processing and processing.casefold() != "on":
        return _protected(group_id, display_name, "Insufficient group metadata", "Protected")
    if mail_enabled is None or security_enabled is None:
        return _protected(group_id, display_name, "Insufficient group metadata", "Protected")
    return _protected(group_id, display_name, "Unsupported group type", "Protected")


def _protected(
    group_id: str,
    display_name: str,
    reason: str,
    status_label: str,
) -> GroupMembershipInventory:
    return GroupMembershipInventory(
        group_id=group_id,
        display_name=display_name,
        action=GroupMembershipAction.PROTECTED,
        protection_reason=reason,
        status_label=status_label,
        is_role_assignable=False,
        exchange_managed=False,
        exchange_group_kind=ExchangeGroupKind.NONE,
    )


def _exchange_candidate(
    group_id: str,
    display_name: str,
    kind: ExchangeGroupKind,
    status_label: str,
    payload: dict[str, object],
) -> GroupMembershipInventory:
    return GroupMembershipInventory(
        group_id=group_id,
        display_name=display_name,
        action=GroupMembershipAction.PROTECTED,
        protection_reason="Exchange-managed group membership",
        status_label=status_label,
        is_role_assignable=False,
        exchange_managed=True,
        exchange_group_kind=kind,
        exchange_primary_smtp=_text(payload.get("mail")),
    )


def _group_types(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    return []


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def read_group_is_role_assignable(
    client: GraphClient,
    group_id: str,
) -> bool | None:
    path = (
        f"/groups/{quote(group_id, safe='')}?$select=isAssignableToRole"
    )
    try:
        payload = client.get(path, capability=GraphCapability.GROUPS_READ)
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    value = payload.get("isAssignableToRole")
    if value is True:
        return True
    if value is False:
        return False
    return None
