"""Eligibility policy for recoverable Entra user deletion (Checkpoint F.1)."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.actions.offboarding_policy import offboard_self_block_reason
from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.models import LiveUser
from mono365.graph.offboarding_advanced_read import discover_direct_directory_roles

_SYNCED_DELETE_BLOCK = (
    "On-premises synchronized accounts cannot be deleted through Mono365."
)
_ROLE_CHECK_PERMISSION_BLOCK = (
    "Privileged administrator protection requires RoleManagement.Read.Directory. "
    "Grant the permission or remove this target before deleting users."
)
_ROLE_CHECK_INCOMPLETE = (
    "Directory role assignments could not be verified. Mono365 will not delete "
    "this account while privileged-role protection is inconclusive."
)
_ROLE_ASSIGNMENT_BLOCK = (
    "This account has an active Microsoft Entra directory role assignment and "
    "cannot be deleted through Mono365."
)
_RECOVERY_GUIDANCE = (
    "Restore deleted users in Microsoft Entra admin center → Users → Deleted users."
)
RECOVERY_GUIDANCE = _RECOVERY_GUIDANCE


@dataclass(frozen=True, slots=True)
class UserDeleteProtectionAssessment:
    block_reason: str | None = None


def delete_user_block_reason(
    user: LiveUser | None,
    *,
    operator_object_id: str,
    target_object_id: str | None,
    client: GraphClient | None,
    granted_capabilities: frozenset[GraphCapability],
) -> str | None:
    self_reason = offboard_self_block_reason(
        operator_object_id=operator_object_id,
        target_object_id=target_object_id,
    )
    if self_reason:
        return (
            "Mono365 will not delete the currently signed-in operator account."
        )
    if user is None:
        return "Live user details are unavailable."
    if user.on_premises_sync_enabled is True:
        return _SYNCED_DELETE_BLOCK
    protection = assess_privileged_role_protection(
        client,
        target_object_id,
        granted_capabilities=granted_capabilities,
    )
    return protection.block_reason


def assess_privileged_role_protection(
    client: GraphClient | None,
    target_object_id: str | None,
    *,
    granted_capabilities: frozenset[GraphCapability],
) -> UserDeleteProtectionAssessment:
    if target_object_id is None:
        return UserDeleteProtectionAssessment(
            block_reason="Target object ID is missing.",
        )
    if GraphCapability.DIRECTORY_ROLE_ASSIGNMENT_READ not in granted_capabilities:
        return UserDeleteProtectionAssessment(block_reason=_ROLE_CHECK_PERMISSION_BLOCK)
    if client is None:
        return UserDeleteProtectionAssessment(block_reason=_ROLE_CHECK_INCOMPLETE)
    assignments, complete, error = discover_direct_directory_roles(client, target_object_id)
    if not complete:
        detail = error or _ROLE_CHECK_INCOMPLETE
        return UserDeleteProtectionAssessment(block_reason=detail)
    if assignments:
        names = ", ".join(
            item.display_name for item in assignments[:3] if item.display_name
        )
        suffix = f": {names}" if names else "."
        return UserDeleteProtectionAssessment(
            block_reason=f"{_ROLE_ASSIGNMENT_BLOCK}{suffix}",
        )
    return UserDeleteProtectionAssessment()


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


__all__ = [
    "UserDeleteProtectionAssessment",
    "assess_privileged_role_protection",
    "delete_user_block_reason",
    "delete_user_pre_state",
    "user_type_label",
    "RECOVERY_GUIDANCE",
]
