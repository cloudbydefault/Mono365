"""Revoke Temporary Access Pass authentication methods via Microsoft Graph."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from mono365.actions.credential_policy import tap_block_reason
from mono365.graph.capabilities import GraphCapability
from mono365.graph.client import GraphClient
from mono365.graph.errors import GraphNetworkError, GraphNotFoundError, GraphPermissionError, GraphRequestError
from mono365.graph.models import GraphSession, LiveUser
from mono365.graph.mutation import GraphMutationClient
from mono365.graph.tap_methods import (
    TapAuthenticationMethod,
    get_user_tap_method,
    read_user_tap_method_state,
)


class TapRevokeOutcome(str, Enum):
    REVOKED = "revoked"
    NOT_FOUND = "not_found"
    METHOD_CHANGED = "method_changed"
    PERMISSION_DENIED = "permission_denied"
    BLOCKED = "blocked"
    UNCERTAIN = "uncertain"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class TapRevokeResult:
    outcome: TapRevokeOutcome
    message: str
    request_id: str | None = None
    method_id: str | None = None


def require_tap_revoke_graph_access(session: GraphSession) -> str | None:
    if GraphCapability.USER_TAP_READWRITE not in session.granted_capabilities:
        return (
            "Temporary Access Pass revoke requires UserAuthMethod-TAP.ReadWrite.All "
            "for the signed-in operator."
        )
    return None


def inspect_tap_for_user(
    client: GraphClient,
    user: LiveUser,
    *,
    session: GraphSession,
) -> tuple[TapAuthenticationMethod | None, TapRevokeResult | None]:
    permission = require_tap_revoke_graph_access(session)
    if permission is not None:
        return None, TapRevokeResult(TapRevokeOutcome.PERMISSION_DENIED, permission)
    operator_id = session.operator.object_id if session.operator else None
    block = tap_block_reason(
        user,
        operator_object_id=operator_id or "",
        target_object_id=user.id,
    )
    if block is not None:
        return None, TapRevokeResult(TapRevokeOutcome.BLOCKED, block)

    method, error_message = read_user_tap_method_state(client, user.id)
    if error_message is not None:
        return None, TapRevokeResult(TapRevokeOutcome.FAILED, error_message)
    if method is None:
        return None, TapRevokeResult(
            TapRevokeOutcome.NOT_FOUND,
            "No Temporary Access Pass method exists for this user.",
        )
    return method, None


def revoke_temporary_access_pass(
    read_client: GraphClient,
    mutation: GraphMutationClient,
    *,
    user: LiveUser,
    expected: TapAuthenticationMethod,
    session: GraphSession,
) -> TapRevokeResult:
    permission = require_tap_revoke_graph_access(session)
    if permission is not None:
        return TapRevokeResult(TapRevokeOutcome.PERMISSION_DENIED, permission)

    operator_id = session.operator.object_id if session.operator else None
    block = tap_block_reason(
        user,
        operator_object_id=operator_id or "",
        target_object_id=user.id,
    )
    if block is not None:
        return TapRevokeResult(TapRevokeOutcome.BLOCKED, block)

    try:
        current = get_user_tap_method(read_client, user.id, expected.method_id)
    except GraphNotFoundError:
        return TapRevokeResult(
            TapRevokeOutcome.NOT_FOUND,
            "The Temporary Access Pass method no longer exists.",
            method_id=expected.method_id,
        )
    except GraphPermissionError:
        return TapRevokeResult(
            TapRevokeOutcome.PERMISSION_DENIED,
            "Microsoft Graph denied access to revalidate the TAP method.",
            method_id=expected.method_id,
        )
    except GraphNetworkError:
        return TapRevokeResult(
            TapRevokeOutcome.UNCERTAIN,
            "Could not revalidate the TAP method before revoke. No delete was attempted.",
            method_id=expected.method_id,
        )
    except GraphRequestError as error:
        return TapRevokeResult(
            TapRevokeOutcome.FAILED,
            error.details.message or "Could not revalidate the TAP method.",
            request_id=error.details.request_id,
            method_id=expected.method_id,
        )

    if not current.matches_snapshot(expected):
        return TapRevokeResult(
            TapRevokeOutcome.METHOD_CHANGED,
            "The Temporary Access Pass changed since it was loaded. "
            "Review the current method and confirm again.",
            method_id=expected.method_id,
        )

    try:
        result = mutation.delete_temporary_access_pass_method(
            user.id,
            expected.method_id,
        )
    except GraphPermissionError:
        return TapRevokeResult(
            TapRevokeOutcome.PERMISSION_DENIED,
            "Microsoft Graph denied the TAP revoke request.",
            method_id=expected.method_id,
        )
    except GraphNetworkError as error:
        return TapRevokeResult(
            TapRevokeOutcome.UNCERTAIN,
            error.details.message
            or "Network error during revoke. Verify in Entra whether the TAP still exists.",
            request_id=error.details.request_id,
            method_id=expected.method_id,
        )
    except GraphRequestError as error:
        if error.details.status == 404:
            return TapRevokeResult(
                TapRevokeOutcome.NOT_FOUND,
                "The Temporary Access Pass was already removed.",
                request_id=error.details.request_id,
                method_id=expected.method_id,
            )
        return TapRevokeResult(
            TapRevokeOutcome.FAILED,
            error.details.message or "Temporary Access Pass revoke failed.",
            request_id=error.details.request_id,
            method_id=expected.method_id,
        )

    if result.status == 204 or (200 <= result.status < 300):
        return TapRevokeResult(
            TapRevokeOutcome.REVOKED,
            "Temporary Access Pass revoked successfully.",
            request_id=result.request_id,
            method_id=expected.method_id,
        )
    return TapRevokeResult(
        TapRevokeOutcome.UNCERTAIN,
        "Microsoft Graph returned an unexpected revoke status. "
        "Verify in Entra whether the TAP still exists.",
        request_id=result.request_id,
        method_id=expected.method_id,
    )
