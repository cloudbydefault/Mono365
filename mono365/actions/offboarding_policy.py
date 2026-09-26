"""Offboarding eligibility and external-user policy."""

from __future__ import annotations

from mono365.actions.user_policy import revoke_sessions_block_reason
from mono365.graph.models import LiveUser

_SELF_OFFBOARD_MESSAGE = (
    "Mono365 will not offboard the currently signed-in operator account."
)


def offboard_self_block_reason(
    *,
    operator_object_id: str,
    target_object_id: str | None,
) -> str | None:
    if target_object_id is None:
        return None
    if operator_object_id.casefold() == target_object_id.casefold():
        return _SELF_OFFBOARD_MESSAGE
    return None


def is_external_user(user: LiveUser | None) -> bool:
    if user is None:
        return False
    if user.external_user_state is not None:
        return True
    if user.user_type is not None and user.user_type.casefold() == "guest":
        return True
    return revoke_sessions_block_reason(user) is not None


def external_revoke_skip_message(user: LiveUser | None) -> str:
    reason = revoke_sessions_block_reason(user)
    if reason:
        return (
            "Microsoft Graph cannot revoke sign-in sessions for this external user "
            "because authentication occurs in the user's home tenant."
        )
    return (
        "Microsoft Graph cannot revoke sign-in sessions for this external user "
        "because authentication occurs in the user's home tenant."
    )
