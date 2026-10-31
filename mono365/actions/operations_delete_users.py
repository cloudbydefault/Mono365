"""Execute recoverable Microsoft Entra user DELETE mutations."""

from __future__ import annotations

from urllib.parse import quote

from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget
from mono365.actions.user_delete_policy import (
    RECOVERY_GUIDANCE,
    delete_user_pre_state,
)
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
    "Microsoft Graph did not confirm whether the deletion completed. Do not "
    "automatically retry DELETE. Verify the account in Microsoft Entra admin center."
)
_ACCEPTED_DETAIL = "Graph accepted deletion (HTTP 204)."
_VERIFICATION_UNAVAILABLE = (
    "Graph accepted deletion (HTTP 204), but follow-up verification against "
    "active users was unavailable. Confirm the account in Microsoft Entra admin center."
)


def execute_delete_user(
    target: ActionTarget,
    mutation: GraphMutationClient,
    users: GraphUsers,
    *,
    requested_change: str = "Delete user (recoverable)",
) -> ActionTargetResult:
    assert target.object_id is not None
    pre_state = delete_user_pre_state(target.live_user)
    try:
        result = mutation.delete_user(target.object_id)
    except GraphPermissionError as error:
        return _failed(
            target,
            error.details.message,
            error.details.request_id,
            pre_state=pre_state,
            requested_change=requested_change,
        )
    except GraphNetworkError as error:
        return _uncertain_after_ambiguity(
            target,
            error.details.message,
            error.details.request_id,
            pre_state=pre_state,
            requested_change=requested_change,
        )
    except GraphRequestError as error:
        if error.details.status == 404:
            return _failed(
                target,
                error.details.message,
                error.details.request_id,
                pre_state=pre_state,
                requested_change=requested_change,
            )
        return _failed(
            target,
            error.details.message,
            error.details.request_id,
            pre_state=pre_state,
            requested_change=requested_change,
        )
    if result.status != 204:
        return _failed(
            target,
            "Unexpected Graph response for user deletion.",
            result.request_id,
            pre_state=pre_state,
            requested_change=requested_change,
        )
    return _verify_after_accepted(
        target,
        users,
        result.request_id,
        pre_state=pre_state,
        requested_change=requested_change,
    )


def _verify_after_accepted(
    target: ActionTarget,
    users: GraphUsers,
    request_id: str | None,
    *,
    pre_state: str,
    requested_change: str,
) -> ActionTargetResult:
    verified = _user_absent_from_active_directory(target, users)
    if verified is True:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.VERIFIED_SUCCESS,
            request_id=request_id,
            pre_state=pre_state,
            requested_change=requested_change,
            step_label=RECOVERY_GUIDANCE,
        )
    if verified is False:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.SUCCEEDED,
            verification=VerificationState.ACKNOWLEDGED_DELAYED,
            request_id=request_id,
            pre_state=pre_state,
            requested_change=requested_change,
            safe_error=f"{_ACCEPTED_DETAIL} {RECOVERY_GUIDANCE}",
        )
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.SUCCEEDED,
        verification=VerificationState.ACKNOWLEDGED_DELAYED,
        request_id=request_id,
        pre_state=pre_state,
        requested_change=requested_change,
        safe_error=f"{_VERIFICATION_UNAVAILABLE} {RECOVERY_GUIDANCE}",
    )


def _uncertain_after_ambiguity(
    target: ActionTarget,
    message: str,
    request_id: str | None,
    *,
    pre_state: str,
    requested_change: str,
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


def _user_absent_from_active_directory(
    target: ActionTarget,
    users: GraphUsers,
) -> bool | None:
    assert target.object_id is not None
    try:
        users.get(target.object_id)
    except GraphNotFoundError:
        return True
    except GraphNetworkError:
        return None
    except GraphRequestError:
        return None
    return False


def _failed(
    target: ActionTarget,
    message: str,
    request_id: str | None,
    *,
    pre_state: str,
    requested_change: str,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.FAILED,
        verification=VerificationState.NOT_APPLICABLE,
        safe_error=message,
        request_id=request_id,
        pre_state=pre_state,
        requested_change=requested_change,
    )
