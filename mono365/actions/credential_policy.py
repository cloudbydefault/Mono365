"""Eligibility policy for credential actions."""

from __future__ import annotations

from mono365.graph.models import LiveUser

_SYNCED_PASSWORD_MESSAGE = (
    "This user is synchronized from on-premises. Mono365 v0.6 does not yet "
    "submit administrator-defined passwords for hybrid password reset."
)
_EXTERNAL_PASSWORD_MESSAGE = (
    "Password reset must be performed in the user's home tenant."
)
_GUEST_PASSWORD_MESSAGE = _EXTERNAL_PASSWORD_MESSAGE
_SELF_PASSWORD_MESSAGE = (
    "Mono365 cannot reset the password for the currently signed-in operator."
)
_SELF_TAP_MESSAGE = (
    "Mono365 cannot create a Temporary Access Pass for the currently signed-in "
    "operator in this flow."
)
_TAP_EXTERNAL_MESSAGE = (
    "Temporary Access Pass creation must be performed in the user's home tenant."
)


def reset_password_block_reason(
    user: LiveUser | None,
    *,
    operator_object_id: str,
    target_object_id: str | None,
) -> str | None:
    if user is None or target_object_id is None:
        return None
    if target_object_id.casefold() == operator_object_id.casefold():
        return _SELF_PASSWORD_MESSAGE
    if user.on_premises_sync_enabled is True:
        return _SYNCED_PASSWORD_MESSAGE
    if user.external_user_state is not None:
        return _EXTERNAL_PASSWORD_MESSAGE
    if user.user_type is not None and user.user_type.casefold() == "guest":
        return _GUEST_PASSWORD_MESSAGE
    return None


def tap_block_reason(
    user: LiveUser | None,
    *,
    operator_object_id: str,
    target_object_id: str | None,
) -> str | None:
    if user is None or target_object_id is None:
        return None
    if target_object_id.casefold() == operator_object_id.casefold():
        return _SELF_TAP_MESSAGE
    if user.external_user_state is not None:
        return _TAP_EXTERNAL_MESSAGE
    if user.user_type is not None and user.user_type.casefold() == "guest":
        return _TAP_EXTERNAL_MESSAGE
    return None


def password_current_state(user: LiveUser | None) -> str:
    if user is not None and user.on_premises_sync_enabled is True:
        return "Synchronized from on-premises"
    return "Cloud-managed account"
