"""Graph mutation executors for v0.5 identity actions."""

from __future__ import annotations

from urllib.parse import quote

from mono365.actions.plan import (
    ActionTargetResult,
    TargetOutcome,
    VerificationState,
)
from mono365.actions.targets import ActionTarget
from mono365.graph.capabilities import GraphCapability
from mono365.graph.errors import GraphPermissionError, GraphRequestError
from mono365.graph.mutation import GraphMutationClient
from mono365.graph.users import GraphUsers


def execute_revoke_sessions(
    target: ActionTarget,
    mutation: GraphMutationClient,
) -> ActionTargetResult:
    assert target.object_id is not None
    path = f"/users/{quote(target.object_id, safe='')}/revokeSignInSessions"
    try:
        result = mutation.post(
            path,
            capability=GraphCapability.USER_REVOKE_SESSIONS,
        )
    except GraphPermissionError as error:
        return _failed(target, error.details.message, error.details.request_id)
    except GraphRequestError as error:
        return _failed(target, error.details.message, error.details.request_id)
    if not result.success:
        return _failed(target, "Revoke sign-in sessions failed.", result.request_id)
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.SUCCEEDED,
        verification=VerificationState.ACKNOWLEDGED_DELAYED,
        request_id=result.request_id,
        pre_state="Sessions active",
        requested_change="Revoke sign-in sessions",
    )


def execute_disable_user(
    target: ActionTarget,
    mutation: GraphMutationClient,
    users: GraphUsers,
) -> ActionTargetResult:
    assert target.object_id is not None
    path = f"/users/{quote(target.object_id, safe='')}"
    try:
        patch_result = mutation.patch(
            path,
            capability=GraphCapability.USER_ENABLE_DISABLE_ACCOUNT,
            json_body={"accountEnabled": False},
        )
    except GraphPermissionError as error:
        return _failed(target, error.details.message, error.details.request_id)
    except GraphRequestError as error:
        return _failed(target, error.details.message, error.details.request_id)
    if not patch_result.success:
        return _failed(target, "Disable user failed.", patch_result.request_id)

    try:
        refreshed = users.get(target.object_id)
    except GraphRequestError as error:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.UNCERTAIN,
            safe_error=error.details.message,
            request_id=patch_result.request_id,
            pre_state="Enabled",
            requested_change="Disabled",
        )
    if refreshed.account_enabled is False:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=patch_result.request_id,
            pre_state="Enabled",
            requested_change="Disabled",
        )
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.SUCCEEDED,
        verification=VerificationState.VERIFICATION_FAILED,
        safe_error="Account is still enabled after disable request.",
        request_id=patch_result.request_id,
        pre_state="Enabled",
        requested_change="Disabled",
    )


def _failed(
    target: ActionTarget,
    message: str,
    request_id: str | None,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.FAILED,
        verification=VerificationState.NOT_APPLICABLE,
        safe_error=message,
        request_id=request_id,
    )
