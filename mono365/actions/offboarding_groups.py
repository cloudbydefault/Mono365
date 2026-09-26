"""Direct group membership classification for offboarding."""

from __future__ import annotations

from mono365.actions.offboarding_inventory import (
    GroupMembershipAction,
    GroupMembershipInventory,
)

_GROUP_SELECT = (
    "id,displayName,groupTypes,membershipRule,membershipRuleProcessingState,"
    "isAssignableToRole,onPremisesSyncEnabled"
)


def group_membership_select() -> str:
    return _GROUP_SELECT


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
    rule = _text(payload.get("membershipRule"))
    if rule:
        return _protected(group_id, display_name, "Dynamic membership", "Dynamic")
    if payload.get("isAssignableToRole") is True:
        return _protected(
            group_id,
            display_name,
            "Role-assignable group",
            "Role-assignable",
        )
    if payload.get("onPremisesSyncEnabled") is True:
        return _protected(
            group_id,
            display_name,
            "Managed from on-premises",
            "On-premises",
        )
    group_types = payload.get("groupTypes")
    if isinstance(group_types, list) and "DynamicMembership" in group_types:
        return _protected(group_id, display_name, "Dynamic membership", "Dynamic")
    processing = _text(payload.get("membershipRuleProcessingState"))
    if processing and processing.casefold() != "on":
        return _protected(
            group_id,
            display_name,
            "Insufficient group metadata",
            "Protected",
        )
    return GroupMembershipInventory(
        group_id=group_id,
        display_name=display_name,
        action=GroupMembershipAction.REMOVABLE,
        status_label="Static cloud",
    )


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


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None
