"""Live Graph resolution for manual action target input."""

from __future__ import annotations

import re
from uuid import UUID

from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.errors import (
    GraphNetworkError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)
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
        except GraphNotFoundError:
            return _unresolved(token, None, "User was not found in the tenant.")
        except GraphPermissionError:
            return _unresolved(
                token,
                None,
                "Could not resolve user: delegated permission or operator role "
                "may be insufficient.",
            )
        except GraphNetworkError:
            return _unresolved(
                token,
                None,
                "Could not resolve user: Microsoft Graph is unreachable.",
            )
        except GraphRequestError as error:
            return _unresolved(token, None, error.details.message)
        except Exception:
            return _unresolved(
                token,
                None,
                "Could not resolve user against live Microsoft Graph.",
            )
        return _from_live(live, token, ActionTargetOrigin.MANUAL_LIVE)

    try:
        matches = users.find_by_upn(token)
    except GraphNotFoundError:
        return _unresolved(token, token, "User was not found in the tenant.")
    except GraphPermissionError:
        return _unresolved(
            token,
            token,
            "Could not resolve user: delegated permission or operator role "
            "may be insufficient.",
        )
    except GraphNetworkError:
        return _unresolved(
            token,
            token,
            "Could not resolve user: Microsoft Graph is unreachable.",
        )
    except GraphRequestError as error:
        return _unresolved(token, token, error.details.message)
    except Exception:
        return _unresolved(
            token,
            token,
            "Could not resolve user against live Microsoft Graph.",
        )

    if len(matches) == 1:
        return _from_live(matches[0], token, ActionTargetOrigin.MANUAL_LIVE)
    if len(matches) > 1:
        return _unresolved(token, token, "Multiple users matched this UPN.")
    return _unresolved(token, token, "User was not found in the tenant.")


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
