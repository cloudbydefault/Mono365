"""Live Graph resolution for manual action target input."""

from __future__ import annotations

import re
from collections.abc import Callable
from uuid import UUID

from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.errors import (
    GraphNetworkError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.models import LiveUser
from mono365.graph.users import GraphUsers

_GUID = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
_SEPARATOR = re.compile(r"[\n\r,;\t]+")

NOT_FOUND_MESSAGE = "No matching live user was found in the connected tenant."


def parse_identifier_lines(text: str) -> tuple[str, ...]:
    tokens: list[str] = []
    for token in _SEPARATOR.split(text):
        value = token.strip()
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
    cleaned = token.strip()
    if not cleaned:
        return _unresolved(
            token,
            None,
            "Enter a UPN, email address, display name, or object ID.",
        )

    if _looks_like_guid(cleaned):
        return _resolve_with_errors(
            token,
            None,
            lambda: users.get(cleaned),
            lambda live: _from_live(live, token, ActionTargetOrigin.MANUAL_LIVE),
        )
    if "@" in cleaned:
        return _resolve_with_errors(
            token,
            cleaned,
            lambda: _lookup_email_identifier(cleaned, users),
            lambda live: _from_live(live, token, ActionTargetOrigin.MANUAL_LIVE),
        )
    return _resolve_with_errors(
        token,
        cleaned,
        lambda: _lookup_display_name(cleaned, users),
        lambda live: _from_live(live, token, ActionTargetOrigin.MANUAL_LIVE),
    )


def _lookup_email_identifier(identifier: str, users: GraphUsers) -> LiveUser:
    matches = users.find_by_upn(identifier)
    if len(matches) > 1:
        raise _ResolutionError("Multiple users matched this UPN.")
    if len(matches) == 1:
        return matches[0]

    mail_matches = users.find_by_mail(identifier)
    if len(mail_matches) > 1:
        raise _ResolutionError("Multiple users matched this email address.")
    if len(mail_matches) == 1:
        return mail_matches[0]

    raise GraphNotFoundError(_not_found_details())


def _lookup_display_name(identifier: str, users: GraphUsers) -> LiveUser:
    candidates = users.find_by_display_name(identifier)
    normalized_input = identifier.strip().casefold()
    exact = tuple(
        user
        for user in candidates
        if user.display_name
        and user.display_name.strip().casefold() == normalized_input
    )
    if not exact:
        raise GraphNotFoundError(_not_found_details())
    if len(exact) > 1:
        raise _ResolutionError(_ambiguous_display_name_message(exact))
    return exact[0]


def _ambiguous_display_name_message(matches: tuple[LiveUser, ...]) -> str:
    upns = [
        user.user_principal_name
        for user in matches
        if user.user_principal_name
    ][:5]
    if not upns:
        return (
            "Multiple live users matched this display name. "
            "Use a UPN or Entra object ID."
        )
    listed = ", ".join(upns)
    return (
        f"Multiple live users matched this display name:\n"
        f"{listed}.\n"
        f"Use a UPN or Entra object ID."
    )


class _ResolutionError(Exception):
    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


def _not_found_details():
    from mono365.graph.errors import GraphErrorDetails

    return GraphErrorDetails(404, "not_found", "missing")


def _resolve_with_errors(
    token: str,
    upn: str | None,
    lookup: Callable[[], LiveUser],
    on_success: Callable[[LiveUser], ActionTarget],
) -> ActionTarget:
    try:
        return on_success(lookup())
    except _ResolutionError as error:
        return _unresolved(token, upn or token, error.message)
    except GraphNotFoundError:
        return _unresolved(token, upn or token, NOT_FOUND_MESSAGE)
    except GraphPermissionError:
        return _unresolved(
            token,
            upn or token,
            "Could not resolve user: delegated permission or operator role "
            "may be insufficient.",
        )
    except GraphNetworkError:
        return _unresolved(
            token,
            upn or token,
            "Could not resolve user: Microsoft Graph is unreachable.",
        )
    except GraphRequestError as error:
        return _unresolved(token, upn or token, error.details.message)
    except Exception:
        return _unresolved(
            token,
            upn or token,
            "Could not resolve user against live Microsoft Graph.",
        )


def _unresolved(token: str, upn: str | None, reason: str) -> ActionTarget:
    return ActionTarget(
        target_type="user",
        object_id=None,
        display_name=None,
        user_principal_name=upn,
        origin=ActionTargetOrigin.MANUAL_LIVE,
        input_token=token,
        resolution_error=reason,
    )


def _from_live(live: LiveUser, token: str, origin: ActionTargetOrigin) -> ActionTarget:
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
