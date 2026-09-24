"""Live-user policy checks for identity actions."""

from __future__ import annotations

from mono365.graph.models import LiveUser

_EXTERNAL_REVOKE_MESSAGE = (
    "Session revocation is not supported for this external user in the "
    "resource tenant."
)
_GUEST_REVOKE_MESSAGE = (
    "Session revocation is not supported for this guest user in the resource "
    "tenant."
)


def revoke_sessions_block_reason(user: LiveUser | None) -> str | None:
    if user is None:
        return None
    if user.external_user_state is not None:
        return _EXTERNAL_REVOKE_MESSAGE
    if user.user_type is not None and user.user_type.casefold() == "guest":
        return _GUEST_REVOKE_MESSAGE
    return None
