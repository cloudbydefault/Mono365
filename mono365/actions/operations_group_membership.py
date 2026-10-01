"""Generic Graph group membership add/remove for manage-memberships workflow."""

from __future__ import annotations

from mono365.actions.group_membership_management import (
    GroupMembershipManagementItem,
    requested_change_label,
)
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget
from mono365.graph.client import GraphClient
from mono365.graph.errors import GraphNetworkError, GraphPermissionError, GraphRequestError
from mono365.graph.group_membership_read import read_direct_group_membership_ids
from mono365.graph.mutation import GraphMutationClient
from mono365.actions.operations_offboarding import execute_remove_group_membership


def execute_add_graph_group_membership(
    target: ActionTarget,
    item: GroupMembershipManagementItem,
    mutation: GraphMutationClient,
    client: GraphClient,
) -> ActionTargetResult:
    assert target.object_id is not None
    label = requested_change_label(item)
    key = item.group_id.casefold()
    read = read_direct_group_membership_ids(client, target.object_id)
    if not read.complete:
        return _blocked(target, label, "Direct membership state could not be verified.")
    if any(value.casefold() == key for value in read.group_ids):
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change=label,
            pre_state="Direct membership already present",
        )
    try:
        result = mutation.add_group_member_reference(item.group_id, target.object_id)
    except GraphPermissionError as error:
        return _result(
            target,
            label,
            TargetOutcome.FAILED,
            VerificationState.NOT_APPLICABLE,
            safe_error=error.details.message,
            request_id=error.details.request_id,
        )
    except GraphNetworkError:
        return _verify_after_ambiguous_add(
            target,
            label,
            client,
            target.object_id,
            item.group_id,
        )
    except GraphRequestError as error:
        return _result(
            target,
            label,
            TargetOutcome.FAILED,
            VerificationState.NOT_APPLICABLE,
            safe_error=error.details.message,
            request_id=error.details.request_id,
        )
    if not result.success:
        return _result(
            target,
            label,
            TargetOutcome.FAILED,
            VerificationState.NOT_APPLICABLE,
            safe_error="Group membership add was not accepted.",
            request_id=result.request_id,
        )
    return _verify_membership_present(
        target,
        label,
        client,
        target.object_id,
        item.group_id,
        request_id=result.request_id,
    )


def execute_remove_graph_group_membership(
    target: ActionTarget,
    item: GroupMembershipManagementItem,
    mutation: GraphMutationClient,
    client: GraphClient,
) -> ActionTargetResult:
    return execute_remove_group_membership(
        target,
        mutation,
        client,
        group_id=item.group_id,
        group_display_name=item.display_name,
    )


def _verify_after_ambiguous_add(
    target: ActionTarget,
    label: str,
    client: GraphClient,
    user_id: str,
    group_id: str,
) -> ActionTargetResult:
    verified = _verify_membership_present(
        target,
        label,
        client,
        user_id,
        group_id,
        request_id=None,
    )
    if verified.outcome is TargetOutcome.SUCCEEDED:
        return verified
    return _result(
        target,
        label,
        TargetOutcome.UNCERTAIN,
        VerificationState.UNCERTAIN,
        safe_error="Network error while adding membership; verification was inconclusive.",
    )


def _verify_membership_present(
    target: ActionTarget,
    label: str,
    client: GraphClient,
    user_id: str,
    group_id: str,
    *,
    request_id: str | None,
) -> ActionTargetResult:
    read = read_direct_group_membership_ids(client, user_id)
    if not read.complete:
        return _result(
            target,
            label,
            TargetOutcome.UNCERTAIN,
            VerificationState.UNCERTAIN,
            safe_error="Could not verify membership after the change.",
            request_id=request_id,
        )
    present = any(value.casefold() == group_id.casefold() for value in read.group_ids)
    if present:
        return _result(
            target,
            label,
            TargetOutcome.SUCCEEDED,
            VerificationState.VERIFIED_SUCCESS,
            pre_state="Missing direct membership",
            request_id=request_id,
        )
    return _result(
        target,
        label,
        TargetOutcome.SUCCEEDED,
        VerificationState.VERIFICATION_FAILED,
        pre_state="Missing direct membership",
        safe_error="Membership was not observed after the Graph add.",
        request_id=request_id,
    )


def _blocked(target: ActionTarget, label: str, message: str) -> ActionTargetResult:
    return _result(
        target,
        label,
        TargetOutcome.BLOCKED,
        VerificationState.NOT_APPLICABLE,
        safe_error=message,
    )


def _result(
    target: ActionTarget,
    requested_change: str,
    outcome: TargetOutcome,
    verification: VerificationState,
    *,
    pre_state: str | None = None,
    safe_error: str | None = None,
    request_id: str | None = None,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=outcome,
        verification=verification,
        requested_change=requested_change,
        pre_state=pre_state,
        safe_error=safe_error,
        request_id=request_id,
    )
