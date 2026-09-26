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
from mono365.graph.errors import (
    GraphNetworkError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.mutation import GraphMutationClient
from mono365.graph.users import GraphUsers

_UNCERTAIN_MESSAGE = (
    "Microsoft Graph did not return a definitive result. The action may have been "
    "applied; verify the target before retrying."
)


def execute_revoke_sessions(
    target: ActionTarget,
    mutation: GraphMutationClient,
    *,
    requested_change: str = "Revoke sign-in sessions",
) -> ActionTargetResult:
    assert target.object_id is not None
    path = f"/users/{quote(target.object_id, safe='')}/revokeSignInSessions"
    try:
        result = mutation.post(
            path,
            capability=GraphCapability.USER_REVOKE_SESSIONS,
        )
    except GraphPermissionError as error:
        return _failed(
            target,
            error.details.message,
            error.details.request_id,
            requested_change=requested_change,
        )
    except GraphNetworkError as error:
        return _uncertain(
            target,
            error.details.message,
            error.details.request_id,
            requested_change=requested_change,
        )
    except GraphRequestError as error:
        return _failed(
            target,
            error.details.message,
            error.details.request_id,
            requested_change=requested_change,
        )
    if not result.success:
        return _failed(
            target,
            "Revoke sign-in sessions failed.",
            result.request_id,
            requested_change=requested_change,
        )
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.SUCCEEDED,
        verification=VerificationState.ACKNOWLEDGED_DELAYED,
        request_id=result.request_id,
        pre_state="Sessions active",
        requested_change=requested_change,
    )


def execute_disable_user(
    target: ActionTarget,
    mutation: GraphMutationClient,
    users: GraphUsers,
    *,
    requested_change: str = "Disabled",
    pre_state_enabled: str = "Enabled",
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
        return _failed(
            target,
            error.details.message,
            error.details.request_id,
            requested_change=requested_change,
        )
    except GraphNetworkError as error:
        return _verify_after_ambiguous_disable(
            target,
            users,
            error.details.message,
            error.details.request_id,
            requested_change=requested_change,
            pre_state_enabled=pre_state_enabled,
        )
    except GraphRequestError as error:
        return _failed(
            target,
            error.details.message,
            error.details.request_id,
            requested_change=requested_change,
        )
    if not patch_result.success:
        return _failed(
            target,
            "Disable user failed.",
            patch_result.request_id,
            requested_change=requested_change,
        )

    return _verify_disabled(
        target,
        users,
        patch_result.request_id,
        requested_change=requested_change,
        pre_state_enabled=pre_state_enabled,
    )


def _verify_after_ambiguous_disable(
    target: ActionTarget,
    users: GraphUsers,
    message: str,
    request_id: str | None,
    *,
    requested_change: str = "Disabled",
    pre_state_enabled: str = "Enabled",
) -> ActionTargetResult:
    verified = _read_disabled_state(target, users)
    if verified is True:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=request_id,
            pre_state=pre_state_enabled,
            requested_change=requested_change,
        )
    return _uncertain(
        target,
        message or _UNCERTAIN_MESSAGE,
        request_id,
        pre_state=pre_state_enabled,
        requested_change=requested_change,
    )


def _verify_disabled(
    target: ActionTarget,
    users: GraphUsers,
    request_id: str | None,
    *,
    requested_change: str = "Disabled",
    pre_state_enabled: str = "Enabled",
) -> ActionTargetResult:
    state = _read_disabled_state(target, users)
    if state is True:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=request_id,
            pre_state=pre_state_enabled,
            requested_change=requested_change,
        )
    if state is False:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFICATION_FAILED,
            safe_error="Account is still enabled after disable request.",
            request_id=request_id,
            pre_state=pre_state_enabled,
            requested_change=requested_change,
        )
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.UNCERTAIN,
        verification=VerificationState.UNCERTAIN,
        safe_error=_UNCERTAIN_MESSAGE,
        request_id=request_id,
        pre_state=pre_state_enabled,
        requested_change=requested_change,
    )


def _read_disabled_state(target: ActionTarget, users: GraphUsers) -> bool | None:
    try:
        refreshed = users.get(target.object_id or "")
    except GraphNetworkError:
        return None
    except GraphRequestError:
        return None
    if refreshed.account_enabled is False:
        return True
    if refreshed.account_enabled is True:
        return False
    return None


def _failed(
    target: ActionTarget,
    message: str,
    request_id: str | None,
    *,
    requested_change: str | None = None,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.FAILED,
        verification=VerificationState.NOT_APPLICABLE,
        safe_error=message,
        request_id=request_id,
        requested_change=requested_change,
    )


def _uncertain(
    target: ActionTarget,
    message: str,
    request_id: str | None,
    *,
    pre_state: str = "Sessions active",
    requested_change: str = "Revoke sign-in sessions",
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.UNCERTAIN,
        verification=VerificationState.UNCERTAIN,
        safe_error=message or _UNCERTAIN_MESSAGE,
        request_id=request_id,
        pre_state=pre_state,
        requested_change=requested_change,
    )
