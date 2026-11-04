"""Revoke Temporary Access Pass authentication methods via Microsoft Graph."""

from __future__ import annotations

from collections.abc import Callable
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


@dataclass(frozen=True, slots=True)
class TapRevokeSessionBinding:
    """Tenant, operator, session generation, and verified UPN for a TAP selection."""

    tenant_id: str
    operator_object_id: str
    session_generation: int
    verified_upn: str


_OPERATOR_REQUIRED_MESSAGE = (
    "Temporary Access Pass revoke requires a signed-in operator with a valid Entra "
    "object ID. Sign out and sign in again."
)


def _operator_object_id(session: GraphSession) -> str | None:
    if session.operator is None:
        return None
    value = session.operator.object_id.strip()
    return value or None


def require_operator_identity(session: GraphSession) -> TapRevokeResult | None:
    if _operator_object_id(session) is None:
        return TapRevokeResult(TapRevokeOutcome.BLOCKED, _OPERATOR_REQUIRED_MESSAGE)
    return None


def build_tap_revoke_session_binding(
    session: GraphSession,
    *,
    session_generation: int,
    verified_upn: str,
) -> tuple[TapRevokeSessionBinding | None, TapRevokeResult | None]:
    blocked = require_operator_identity(session)
    if blocked is not None:
        return None, blocked
    normalized_upn = verified_upn.strip()
    if not normalized_upn:
        return None, TapRevokeResult(
            TapRevokeOutcome.FAILED,
            "Enter a user principal name to verify.",
        )
    operator_id = _operator_object_id(session)
    assert operator_id is not None
    return (
        TapRevokeSessionBinding(
            tenant_id=session.tenant_id.strip(),
            operator_object_id=operator_id,
            session_generation=session_generation,
            verified_upn=normalized_upn,
        ),
        None,
    )


def verify_tap_revoke_session_binding(
    binding: TapRevokeSessionBinding,
    session: GraphSession,
    *,
    session_generation: int,
) -> TapRevokeResult | None:
    if session_generation != binding.session_generation:
        return TapRevokeResult(
            TapRevokeOutcome.BLOCKED,
            "The Microsoft Graph session changed. Verify the user and TAP again before revoking.",
        )
    if session.tenant_id.strip().casefold() != binding.tenant_id.casefold():
        return TapRevokeResult(
            TapRevokeOutcome.BLOCKED,
            "The signed-in tenant changed. Verify the user and TAP again before revoking.",
        )
    operator_id = _operator_object_id(session)
    if operator_id is None:
        return TapRevokeResult(TapRevokeOutcome.BLOCKED, _OPERATOR_REQUIRED_MESSAGE)
    if operator_id.casefold() != binding.operator_object_id.casefold():
        return TapRevokeResult(
            TapRevokeOutcome.BLOCKED,
            "The signed-in operator changed. Verify the user and TAP again before revoking.",
        )
    return None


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
    blocked = require_operator_identity(session)
    if blocked is not None:
        return None, blocked
    operator_id = _operator_object_id(session)
    assert operator_id is not None
    block = tap_block_reason(
        user,
        operator_object_id=operator_id,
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


LiveSessionResolver = Callable[[], tuple[GraphSession | None, int]]


def _resolve_bound_session(
    binding: TapRevokeSessionBinding,
    resolve_live_session: LiveSessionResolver,
) -> tuple[GraphSession | None, int, TapRevokeResult | None]:
    session, session_generation = resolve_live_session()
    if session is None:
        return (
            None,
            session_generation,
            TapRevokeResult(
                TapRevokeOutcome.BLOCKED,
                "The Microsoft Graph session is no longer available. "
                "Verify the user and TAP again before revoking.",
            ),
        )
    mismatch = verify_tap_revoke_session_binding(
        binding,
        session,
        session_generation=session_generation,
    )
    if mismatch is not None:
        return None, session_generation, mismatch
    return session, session_generation, None


def revoke_temporary_access_pass(
    read_client: GraphClient,
    mutation: GraphMutationClient,
    *,
    user: LiveUser,
    expected: TapAuthenticationMethod,
    binding: TapRevokeSessionBinding,
    resolve_live_session: LiveSessionResolver,
) -> TapRevokeResult:
    session, _generation, mismatch = _resolve_bound_session(binding, resolve_live_session)
    if mismatch is not None:
        return mismatch
    assert session is not None

    permission = require_tap_revoke_graph_access(session)
    if permission is not None:
        return TapRevokeResult(TapRevokeOutcome.PERMISSION_DENIED, permission)

    blocked = require_operator_identity(session)
    if blocked is not None:
        return blocked

    operator_id = _operator_object_id(session)
    assert operator_id is not None
    block = tap_block_reason(
        user,
        operator_object_id=operator_id,
        target_object_id=user.id,
    )
    if block is not None:
        return TapRevokeResult(TapRevokeOutcome.BLOCKED, block)

    verified_upn = user.user_principal_name.strip() if user.user_principal_name else ""
    if not verified_upn or verified_upn.casefold() != binding.verified_upn.casefold():
        return TapRevokeResult(
            TapRevokeOutcome.BLOCKED,
            "The verified user does not match the current UPN. Verify again before revoking.",
        )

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

    session, _generation, mismatch = _resolve_bound_session(binding, resolve_live_session)
    if mismatch is not None:
        return mismatch
    assert session is not None

    permission = require_tap_revoke_graph_access(session)
    if permission is not None:
        return TapRevokeResult(TapRevokeOutcome.PERMISSION_DENIED, permission)

    blocked = require_operator_identity(session)
    if blocked is not None:
        return blocked

    operator_id = _operator_object_id(session)
    assert operator_id is not None
    block = tap_block_reason(
        user,
        operator_object_id=operator_id,
        target_object_id=user.id,
    )
    if block is not None:
        return TapRevokeResult(TapRevokeOutcome.BLOCKED, block)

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

    if result.status == 204:
        return TapRevokeResult(
            TapRevokeOutcome.REVOKED,
            "Temporary Access Pass revoked successfully.",
            request_id=result.request_id,
            method_id=expected.method_id,
        )

    if 200 <= result.status < 300:
        return _outcome_after_unexpected_delete_success(
            read_client,
            user.id,
            expected.method_id,
            request_id=result.request_id,
        )

    return TapRevokeResult(
        TapRevokeOutcome.UNCERTAIN,
        "Microsoft Graph returned an unexpected revoke status. "
        "Verify in Entra whether the TAP still exists.",
        request_id=result.request_id,
        method_id=expected.method_id,
    )


def _outcome_after_unexpected_delete_success(
    read_client: GraphClient,
    user_object_id: str,
    method_id: str,
    *,
    request_id: str | None,
) -> TapRevokeResult:
    try:
        get_user_tap_method(read_client, user_object_id, method_id)
    except GraphNotFoundError:
        return TapRevokeResult(
            TapRevokeOutcome.REVOKED,
            "Temporary Access Pass is no longer present after revoke.",
            request_id=request_id,
            method_id=method_id,
        )
    except GraphPermissionError:
        return TapRevokeResult(
            TapRevokeOutcome.UNCERTAIN,
            "Revoke returned an unexpected success status and the TAP could not be "
            "re-checked. Verify in Entra whether the method still exists.",
            request_id=request_id,
            method_id=method_id,
        )
    except GraphNetworkError as error:
        return TapRevokeResult(
            TapRevokeOutcome.UNCERTAIN,
            error.details.message
            or "Revoke returned an unexpected success status. "
            "Verify in Entra whether the TAP still exists.",
            request_id=error.details.request_id or request_id,
            method_id=method_id,
        )
    except GraphRequestError as error:
        return TapRevokeResult(
            TapRevokeOutcome.UNCERTAIN,
            error.details.message
            or "Revoke returned an unexpected success status. "
            "Verify in Entra whether the TAP still exists.",
            request_id=error.details.request_id or request_id,
            method_id=method_id,
        )
    return TapRevokeResult(
        TapRevokeOutcome.UNCERTAIN,
        "Revoke returned an unexpected success status and the TAP still appears "
        "to exist. Verify in Entra before retrying.",
        request_id=request_id,
        method_id=method_id,
    )
