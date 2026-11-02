"""Eligibility policy for recoverable Entra user deletion (soft delete)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from mono365.actions.offboarding_policy import offboard_self_block_reason
from mono365.actions.plan import TargetEligibility
from mono365.graph.models import LiveUser

_SYNCED_DELETE_BLOCK = (
    "On-premises synchronized accounts cannot be deleted through Mono365."
)
_OPERATOR_UNVERIFIED_BLOCK = (
    "Mono365 could not verify the signed-in operator identity. "
    "Sign out and reconnect before deleting users."
)
_RECOVERY_GUIDANCE = (
    "Restore deleted users in Microsoft Entra admin center → Users → Deleted users."
)
RECOVERY_GUIDANCE = _RECOVERY_GUIDANCE


class UserDeleteBlockCode(str, Enum):
    NONE = "none"
    OPERATOR_UNVERIFIED = "operator_unverified"
    SELF = "self"
    SYNCED = "synced"
    LIVE_USER_UNAVAILABLE = "live_user_unavailable"


@dataclass(frozen=True, slots=True)
class UserDeleteProtectionAssessment:
    code: UserDeleteBlockCode = UserDeleteBlockCode.NONE
    block_reason: str | None = None

    @property
    def allows_delete(self) -> bool:
        return self.code is UserDeleteBlockCode.NONE and self.block_reason is None


def eligibility_for_delete_block(code: UserDeleteBlockCode) -> TargetEligibility:
    if code is UserDeleteBlockCode.SELF:
        return TargetEligibility.BLOCKED_SELF_DISABLE
    if code is UserDeleteBlockCode.SYNCED:
        return TargetEligibility.BLOCKED_EXTERNAL
    if code in {
        UserDeleteBlockCode.OPERATOR_UNVERIFIED,
        UserDeleteBlockCode.LIVE_USER_UNAVAILABLE,
    }:
        return TargetEligibility.BLOCKED_UNRESOLVED
    return TargetEligibility.BLOCKED_AUTH


def assess_user_delete_protection(
    user: LiveUser | None,
    *,
    operator_object_id: str | None,
    target_object_id: str | None,
) -> UserDeleteProtectionAssessment:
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
    return UserDeleteProtectionAssessment()


def delete_user_block_reason(
    user: LiveUser | None,
    *,
    operator_object_id: str | None,
    target_object_id: str | None,
) -> str | None:
    assessment = assess_user_delete_protection(
        user,
        operator_object_id=operator_object_id,
        target_object_id=target_object_id,
    )
    return assessment.block_reason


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
    "assess_user_delete_protection",
    "delete_user_block_reason",
    "delete_user_pre_state",
    "eligibility_for_delete_block",
    "user_type_label",
    "RECOVERY_GUIDANCE",
]
