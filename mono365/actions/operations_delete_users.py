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
_VERIFICATION_PARSE_FAILURE = (
    "Graph accepted deletion (HTTP 204), but verification could not be completed "
    "due to an unexpected response. Confirm the account in Microsoft Entra admin center."
)
_DELETE_DENIED_403_GUIDANCE = (
    "Deletion denied by Microsoft Graph (HTTP 403). This account may have a "
    "privileged administrator role, or your signed-in account may lack the "
    "permissions required to delete it. Check the target account under "
    "Microsoft Entra → Users → Assigned roles. This user was not deleted."
)
_DELETE_DENIED_403_STEP = "Deletion denied · HTTP 403"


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
        if error.details.status == 403:
            return _failed(
                target,
                _delete_denied_403_message(
                    error.details.message,
                    error.details.request_id,
                ),
                error.details.request_id,
                pre_state=pre_state,
                requested_change=requested_change,
                step_label=_DELETE_DENIED_403_STEP,
            )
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
    verified, verification_note = _user_absent_from_active_directory(target, users)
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
    message = verification_note or _VERIFICATION_UNAVAILABLE
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.SUCCEEDED,
        verification=VerificationState.ACKNOWLEDGED_DELAYED,
        request_id=request_id,
        pre_state=pre_state,
        requested_change=requested_change,
        safe_error=f"{message} {RECOVERY_GUIDANCE}",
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
) -> tuple[bool | None, str | None]:
    assert target.object_id is not None
    try:
        users.get(target.object_id)
    except GraphNotFoundError:
        return True, None
    except GraphNetworkError:
        return None, _VERIFICATION_UNAVAILABLE
    except GraphPermissionError:
        return None, _VERIFICATION_UNAVAILABLE
    except GraphRequestError:
        return None, _VERIFICATION_UNAVAILABLE
    except (ValueError, TypeError):
        return None, _VERIFICATION_PARSE_FAILURE
    return False, None


def _delete_denied_403_message(
    graph_message: str | None,
    request_id: str | None,
) -> str:
    parts = [_DELETE_DENIED_403_GUIDANCE]
    if graph_message and graph_message.strip():
        parts.append(f"Graph: {graph_message.strip()}")
    if request_id:
        parts.append(f"Request ID: {request_id}")
    return "\n".join(parts)


def _failed(
    target: ActionTarget,
    message: str,
    request_id: str | None,
    *,
    pre_state: str,
    requested_change: str,
    step_label: str | None = None,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.FAILED,
        verification=VerificationState.NOT_APPLICABLE,
        safe_error=message,
        request_id=request_id,
        pre_state=pre_state,
        requested_change=requested_change,
        step_label=step_label,
    )
