"""Direct group membership classification for offboarding."""

from __future__ import annotations

from mono365.actions.offboarding_inventory import (
    GroupMembershipAction,
    GroupMembershipInventory,
)

_GROUP_METADATA_SELECT = (
    "id,displayName,groupTypes,membershipRule,membershipRuleProcessingState,"
    "isAssignableToRole,onPremisesSyncEnabled,mailEnabled,securityEnabled"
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
        return _protected(group_id, display_name, "Role-assignable group", "Role-assignable")
    if payload.get("onPremisesSyncEnabled") is True:
        return _protected(group_id, display_name, "Managed from on-premises", "On-premises")
    mail_enabled = payload.get("mailEnabled")
    security_enabled = payload.get("securityEnabled")
    is_unified = "Unified" in group_types
    if mail_enabled is True and security_enabled is False and not is_unified:
        return _protected(group_id, display_name, "Distribution group", "Distribution")
    if mail_enabled is True and security_enabled is True and not is_unified:
        return _protected(
            group_id,
            display_name,
            "Mail-enabled security group",
            "Mail-enabled security",
        )
    if is_unified:
        return GroupMembershipInventory(
            group_id=group_id,
            display_name=display_name,
            action=GroupMembershipAction.REMOVABLE,
            status_label="Microsoft 365",
        )
    if security_enabled is True and mail_enabled is False:
        return GroupMembershipInventory(
            group_id=group_id,
            display_name=display_name,
            action=GroupMembershipAction.REMOVABLE,
            status_label="Static cloud security",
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
    )


def _group_types(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    return []


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None
