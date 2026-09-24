"""Live Graph resolution for manual action target input."""

from __future__ import annotations

import re
from uuid import UUID

from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.users import GraphUsers

_GUID = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


def parse_identifier_lines(text: str) -> tuple[str, ...]:
    tokens: list[str] = []
    for line in text.replace(";", "\n").replace(",", "\n").splitlines():
        value = line.strip()
        if value:
            tokens.append(value)
    seen: dict[str, str] = {}
    for token in tokens:
        key = token.casefold()
        if key not in seen:
            seen[key] = token
    return tuple(seen.values())


def resolve_manual_users(
    identifiers: tuple[str, ...],
    users: GraphUsers,
) -> tuple[ActionTarget, ...]:
    resolved: list[ActionTarget] = []
    for token in identifiers:
        resolved.append(_resolve_one(token, users))
    return tuple(resolved)


def _resolve_one(token: str, users: GraphUsers) -> ActionTarget:
    if _looks_like_guid(token):
        try:
            live = users.get(token)
        except Exception as error:
            return ActionTarget(
                target_type="user",
                object_id=None,
                display_name=None,
                user_principal_name=None,
                origin=ActionTargetOrigin.MANUAL_LIVE,
                input_token=token,
                resolution_error=_safe_resolution_error(error),
            )
        return _from_live(live, token, ActionTargetOrigin.MANUAL_LIVE)

    matches = users.find_by_upn(token)
    if len(matches) == 1:
        return _from_live(matches[0], token, ActionTargetOrigin.MANUAL_LIVE)
    if len(matches) > 1:
        return ActionTarget(
            target_type="user",
            object_id=None,
            display_name=None,
            user_principal_name=token,
            origin=ActionTargetOrigin.MANUAL_LIVE,
            input_token=token,
            resolution_error="Multiple users matched this UPN.",
        )
    return ActionTarget(
        target_type="user",
        object_id=None,
        display_name=None,
        user_principal_name=token,
        origin=ActionTargetOrigin.MANUAL_LIVE,
        input_token=token,
        resolution_error="User was not found in the tenant.",
    )


def _from_live(live, token: str, origin: ActionTargetOrigin) -> ActionTarget:
    return ActionTarget(
        target_type="user",
        object_id=live.id,
        display_name=live.display_name,
        user_principal_name=live.user_principal_name,
        origin=origin,
        live_user=live,
        input_token=token,
    )


def _looks_like_guid(value: str) -> bool:
    if _GUID.fullmatch(value.strip()):
        return True
    try:
        UUID(value.strip())
        return True
    except ValueError:
        return False


def _safe_resolution_error(error: Exception) -> str:
    from mono365.graph.errors import GraphPermissionError, GraphRequestError

    if isinstance(error, GraphPermissionError):
        return (
            "Could not resolve user: delegated permission or operator role "
            "may be insufficient."
        )
    if isinstance(error, GraphRequestError):
        return error.details.message
    return "Could not resolve user against live Microsoft Graph."
