"""Eligibility policy for recoverable Entra user deletion (Checkpoint F.1 / F.1.1 / F.1.2)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from mono365.actions.offboarding_groups import read_group_is_role_assignable
from mono365.actions.offboarding_policy import offboard_self_block_reason
from mono365.actions.plan import TargetEligibility
from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.user_delete_discovery_read import (
    discover_direct_directory_roles_for_delete as discover_direct_directory_roles,
    discover_eligible_directory_roles_for_delete as discover_eligible_directory_roles,
    discover_pim_group_eligibility_for_delete as discover_pim_group_eligibility_schedule_instances,
    read_direct_group_memberships_for_delete as read_direct_group_memberships,
)
from mono365.graph.models import LiveUser
from mono365.graph.user_delete_pim_groups_read import PimGroupEligibilityScheduleInventory

_SYNCED_DELETE_BLOCK = (
    "On-premises synchronized accounts cannot be deleted through Mono365."
)
_OPERATOR_UNVERIFIED_BLOCK = (
    "Mono365 could not verify the signed-in operator identity. "
    "Sign out and reconnect before deleting users."
)
_ROLE_ASSIGNABLE_GROUP_BLOCK = (
    "This account is a member of a role-assignable group and cannot be "
    "deleted through Mono365 while that membership is present."
)
_DIRECT_ROLE_BLOCK = (
    "This account has an active Microsoft Entra directory role assignment and "
    "cannot be deleted through Mono365."
)
_PIM_ELIGIBLE_BLOCK = (
    "This account has PIM-eligible directory role assignments and cannot be "
    "deleted through Mono365."
)
_PIM_ELIGIBLE_GROUP_BLOCK = (
    "This account is eligible for privileged access to a role-assignable group "
    "and cannot be deleted through Mono365."
)
_RECOVERY_GUIDANCE = (
    "Restore deleted users in Microsoft Entra admin center → Users → Deleted users."
)
RECOVERY_GUIDANCE = _RECOVERY_GUIDANCE

_DELETE_PROTECTION_CAPABILITIES = frozenset(
    {
        GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ,
        GraphCapability.ROLE_ELIGIBILITY_READ,
        GraphCapability.GROUP_MEMBERS_READ,
        GraphCapability.GROUPS_READ,
        GraphCapability.PRIVILEGED_GROUP_ELIGIBILITY_READ,
    }
)


class UserDeleteBlockCode(str, Enum):
    NONE = "none"
    OPERATOR_UNVERIFIED = "operator_unverified"
    SELF = "self"
    SYNCED = "synced"
    DIRECT_DIRECTORY_ROLE = "direct_directory_role"
    PIM_ELIGIBLE_ROLE = "pim_eligible_role"
    PIM_ELIGIBLE_ROLE_ASSIGNABLE_GROUP = "pim_eligible_role_assignable_group"
    ROLE_ASSIGNABLE_GROUP = "role_assignable_group"
    DISCOVERY_INCOMPLETE = "discovery_incomplete"
    MISSING_CAPABILITY = "missing_capability"
    LIVE_USER_UNAVAILABLE = "live_user_unavailable"


@dataclass(frozen=True, slots=True)
class UserDeleteProtectionAssessment:
    code: UserDeleteBlockCode = UserDeleteBlockCode.NONE
    block_reason: str | None = None
    missing_capabilities: frozenset[GraphCapability] = frozenset()

    @property
    def allows_delete(self) -> bool:
        return self.code is UserDeleteBlockCode.NONE and self.block_reason is None


def eligibility_for_delete_block(code: UserDeleteBlockCode) -> TargetEligibility:
    if code is UserDeleteBlockCode.SELF:
        return TargetEligibility.BLOCKED_SELF_DISABLE
    if code is UserDeleteBlockCode.SYNCED:
        return TargetEligibility.BLOCKED_EXTERNAL
    if code is UserDeleteBlockCode.MISSING_CAPABILITY:
        return TargetEligibility.BLOCKED_PERMISSION
    if code in {
        UserDeleteBlockCode.OPERATOR_UNVERIFIED,
        UserDeleteBlockCode.DISCOVERY_INCOMPLETE,
    }:
        return TargetEligibility.BLOCKED_UNRESOLVED
    return TargetEligibility.BLOCKED_AUTH


def assess_user_delete_protection(
    client: GraphClient | None,
    user: LiveUser | None,
    *,
    operator_object_id: str | None,
    target_object_id: str | None,
    granted_capabilities: frozenset[GraphCapability],
) -> UserDeleteProtectionAssessment:
    missing = _DELETE_PROTECTION_CAPABILITIES - granted_capabilities
    if missing:
        scope_names = ", ".join(sorted(scope_label(cap) for cap in missing))
        return UserDeleteProtectionAssessment(
            code=UserDeleteBlockCode.MISSING_CAPABILITY,
            block_reason=(
                "Privileged administrator protection requires additional delegated "
                f"permissions: {scope_names}."
            ),
            missing_capabilities=missing,
        )
    if not _operator_object_id_valid(operator_object_id):
        return UserDeleteProtectionAssessment(
            code=UserDeleteBlockCode.OPERATOR_UNVERIFIED,
            block_reason=_OPERATOR_UNVERIFIED_BLOCK,
        )
    assert operator_object_id is not None
    if offboard_self_block_reason(
        operator_object_id=operator_object_id,
        target_object_id=target_object_id,
    ):
        return UserDeleteProtectionAssessment(
            code=UserDeleteBlockCode.SELF,
            block_reason=(
                "Mono365 will not delete the currently signed-in operator account."
            ),
        )
    if user is None:
        return UserDeleteProtectionAssessment(
            code=UserDeleteBlockCode.LIVE_USER_UNAVAILABLE,
            block_reason="Live user details are unavailable.",
        )
    if user.on_premises_sync_enabled is True:
        return UserDeleteProtectionAssessment(
            code=UserDeleteBlockCode.SYNCED,
            block_reason=_SYNCED_DELETE_BLOCK,
        )
    if client is None:
        return UserDeleteProtectionAssessment(
            code=UserDeleteBlockCode.DISCOVERY_INCOMPLETE,
            block_reason=(
                "Directory role assignments could not be verified. Mono365 will not "
                "delete this account while privileged-role protection is inconclusive."
            ),
        )
    object_id = target_object_id or user.id
    if not object_id:
        return UserDeleteProtectionAssessment(
            code=UserDeleteBlockCode.LIVE_USER_UNAVAILABLE,
            block_reason="Target object ID is missing.",
        )

    direct_roles, direct_complete, direct_error = discover_direct_directory_roles(
        client,
        object_id,
    )
    if not direct_complete:
        return UserDeleteProtectionAssessment(
            code=UserDeleteBlockCode.DISCOVERY_INCOMPLETE,
            block_reason=direct_error
            or (
                "Directory role assignments could not be verified. Mono365 will not "
                "delete this account while privileged-role protection is inconclusive."
            ),
        )
    if direct_roles:
        names = ", ".join(item.display_name for item in direct_roles[:3] if item.display_name)
        suffix = f": {names}" if names else "."
        return UserDeleteProtectionAssessment(
            code=UserDeleteBlockCode.DIRECT_DIRECTORY_ROLE,
            block_reason=f"{_DIRECT_ROLE_BLOCK}{suffix}",
        )

    eligible_roles, eligible_complete, eligible_error = discover_eligible_directory_roles(
        client,
        object_id,
    )
    if not eligible_complete:
        return UserDeleteProtectionAssessment(
            code=UserDeleteBlockCode.DISCOVERY_INCOMPLETE,
            block_reason=eligible_error
            or (
                "PIM eligibility could not be verified. Mono365 will not delete this "
                "account while privileged-role protection is inconclusive."
            ),
        )
    if eligible_roles:
        names = ", ".join(
            item.display_name for item in eligible_roles[:3] if item.display_name
        )
        suffix = f": {names}" if names else "."
        return UserDeleteProtectionAssessment(
            code=UserDeleteBlockCode.PIM_ELIGIBLE_ROLE,
            block_reason=f"{_PIM_ELIGIBLE_BLOCK}{suffix}",
        )

    group_block = _assess_direct_group_role_assignable_membership(client, object_id)
    if group_block is not None:
        return group_block

    pim_group_block = _assess_pim_group_eligibility(client, object_id)
    if pim_group_block is not None:
        return pim_group_block

    return UserDeleteProtectionAssessment()


def _assess_direct_group_role_assignable_membership(
    client: GraphClient,
    object_id: str,
) -> UserDeleteProtectionAssessment | None:
    groups_result = read_direct_group_memberships(client, object_id)
    if not groups_result.membership_complete or not groups_result.metadata_complete:
        return UserDeleteProtectionAssessment(
            code=UserDeleteBlockCode.DISCOVERY_INCOMPLETE,
            block_reason=(
                "Group memberships could not be fully verified. Mono365 will not delete "
                "this account while role-assignable group protection is inconclusive."
            ),
        )
    blocked_names: list[str] = []
    for item in groups_result.groups:
        if not item.group_id:
            return UserDeleteProtectionAssessment(
                code=UserDeleteBlockCode.DISCOVERY_INCOMPLETE,
                block_reason=(
                    "Group role-assignability could not be verified for a direct "
                    "membership."
                ),
            )
        assignable = read_group_is_role_assignable(client, item.group_id)
        if assignable is None:
            return UserDeleteProtectionAssessment(
                code=UserDeleteBlockCode.DISCOVERY_INCOMPLETE,
                block_reason=(
                    "Could not read isAssignableToRole for a direct group membership. "
                    "Mono365 will not delete this account while protection is inconclusive."
                ),
            )
        if assignable is True:
            blocked_names.append(item.display_name or item.group_id)
    if blocked_names:
        names = ", ".join(blocked_names[:3])
        suffix = f": {names}" if names else "."
        return UserDeleteProtectionAssessment(
            code=UserDeleteBlockCode.ROLE_ASSIGNABLE_GROUP,
            block_reason=f"{_ROLE_ASSIGNABLE_GROUP_BLOCK}{suffix}",
        )
    return None


def _assess_pim_group_eligibility(
    client: GraphClient,
    object_id: str,
) -> UserDeleteProtectionAssessment | None:
    schedules, complete, error = discover_pim_group_eligibility_schedule_instances(
        client,
        object_id,
    )
    if not complete:
        return UserDeleteProtectionAssessment(
            code=UserDeleteBlockCode.DISCOVERY_INCOMPLETE,
            block_reason=error
            or (
                "PIM for Groups eligibility could not be verified. Mono365 will not "
                "delete this account while privileged group protection is inconclusive."
            ),
        )
    if not schedules:
        return None
    role_assignable_group_ids = _role_assignable_groups_from_pim_schedules(
        client,
        schedules,
    )
    if role_assignable_group_ids is None:
        return UserDeleteProtectionAssessment(
            code=UserDeleteBlockCode.DISCOVERY_INCOMPLETE,
            block_reason=(
                "Could not resolve role-assignability for a PIM for Groups "
                "eligibility schedule."
            ),
        )
    if role_assignable_group_ids:
        names = ", ".join(role_assignable_group_ids[:3])
        suffix = f": {names}" if names else "."
        return UserDeleteProtectionAssessment(
            code=UserDeleteBlockCode.PIM_ELIGIBLE_ROLE_ASSIGNABLE_GROUP,
            block_reason=f"{_PIM_ELIGIBLE_GROUP_BLOCK}{suffix}",
        )
    return None


def _role_assignable_groups_from_pim_schedules(
    client: GraphClient,
    schedules: tuple[PimGroupEligibilityScheduleInventory, ...],
) -> list[str] | None:
    """Return display names/ids of role-assignable groups referenced by schedules."""

    blocked: list[str] = []
    seen: set[str] = set()
    for item in schedules:
        key = item.group_id.casefold()
        if key in seen:
            continue
        seen.add(key)
        assignable = read_group_is_role_assignable(client, item.group_id)
        if assignable is None:
            return None
        if assignable is True:
            blocked.append(item.group_id)
    return blocked


def delete_user_block_reason(
    user: LiveUser | None,
    *,
    operator_object_id: str | None,
    target_object_id: str | None,
    client: GraphClient | None,
    granted_capabilities: frozenset[GraphCapability],
) -> str | None:
    assessment = assess_user_delete_protection(
        client,
        user,
        operator_object_id=operator_object_id,
        target_object_id=target_object_id,
        granted_capabilities=granted_capabilities,
    )
    return assessment.block_reason


def assess_privileged_role_protection(
    client: GraphClient | None,
    target_object_id: str | None,
    *,
    granted_capabilities: frozenset[GraphCapability],
) -> UserDeleteProtectionAssessment:
    """Legacy entry point; runs full delete protection with a non-target operator."""

    return assess_user_delete_protection(
        client,
        None,
        operator_object_id="00000000-0000-4000-8000-000000000099",
        target_object_id=target_object_id,
        granted_capabilities=granted_capabilities,
    )


def user_type_label(user: LiveUser | None) -> str:
    if user is None or user.user_type is None:
        return "Member"
    if user.user_type.casefold() == "guest":
        return "Guest"
    return user.user_type


def delete_user_pre_state(user: LiveUser | None) -> str:
    enabled = "Unknown"
    if user is not None:
        if user.account_enabled is True:
            enabled = "Enabled"
        elif user.account_enabled is False:
            enabled = "Disabled"
    return f"{user_type_label(user)} · {enabled}"


def scope_label(capability: GraphCapability) -> str:
    from mono365.graph.capabilities import scope_for

    return scope_for(capability)


def _operator_object_id_valid(operator_object_id: str | None) -> bool:
    if operator_object_id is None:
        return False
    trimmed = operator_object_id.strip()
    if not trimmed:
        return False
    return trimmed.casefold() not in {"00000000-0000-0000-0000-000000000000", "none"}


__all__ = [
    "UserDeleteBlockCode",
    "UserDeleteProtectionAssessment",
    "assess_privileged_role_protection",
    "assess_user_delete_protection",
    "delete_user_block_reason",
    "delete_user_pre_state",
    "eligibility_for_delete_block",
    "user_type_label",
    "RECOVERY_GUIDANCE",
]
