"""Privileged role-assignable group membership removal."""

from __future__ import annotations

from urllib.parse import quote

from mono365.actions.offboarding_groups import read_group_is_role_assignable
from mono365.actions.operations_offboarding import (
    _is_member,
    _uncertain,
    _verify_membership_after_ambiguity,
    _verify_membership_removed,
)
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget
from mono365.graph.client import GraphClient
from mono365.graph.errors import GraphNetworkError, GraphPermissionError, GraphRequestError
from mono365.graph.mutation import GraphMutationClient

_PRIVILEGED_GROUP_PERMISSION_MESSAGE = (
    "Role-assignable group membership could not be removed. The delegated "
    "permissions or signed-in administrator role may not permit this privileged "
    "group change."
)
_METADATA_BLOCKED_MESSAGE = (
    "The group is no longer verified as role-assignable. No membership change was made."
)
_MEMBERSHIP_UNVERIFIED = (
    "Current group membership could not be verified before removal."
)


def execute_remove_role_assignable_group_membership(
    target: ActionTarget,
    mutation: GraphMutationClient,
    client: GraphClient,
    *,
    group_id: str,
    group_display_name: str,
) -> ActionTargetResult:
    assert target.object_id is not None
    path = (
        f"/groups/{quote(group_id, safe='')}/members/"
        f"{quote(target.object_id, safe='')}/$ref"
    )
    label = f"Remove role-assignable group: {group_display_name}"
    membership = _is_member(client, target.object_id, group_id)
    if membership is False:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change=label,
            pre_state="Member",
        )
    if membership is None:
        return _uncertain(target, None, label, _MEMBERSHIP_UNVERIFIED)
    role_assignable = read_group_is_role_assignable(client, group_id)
    if role_assignable is None:
        return _uncertain(
            target,
            None,
            label,
            "Group metadata could not be verified before removal.",
        )
    if role_assignable is False:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.BLOCKED,
            verification=VerificationState.NOT_APPLICABLE,
            safe_error=_METADATA_BLOCKED_MESSAGE,
            requested_change=label,
        )
    try:
        result = mutation.delete_role_assignable_group_member_reference(path)
    except GraphPermissionError as error:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.FAILED,
            verification=VerificationState.NOT_APPLICABLE,
            safe_error=_PRIVILEGED_GROUP_PERMISSION_MESSAGE,
            request_id=error.details.request_id,
            requested_change=label,
        )
    except GraphNetworkError as error:
        return _verify_membership_after_ambiguity(
            target,
            client,
            group_id,
            error.details.request_id,
            label,
            error.details.message,
        )
    except GraphRequestError as error:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.FAILED,
            verification=VerificationState.NOT_APPLICABLE,
            safe_error=error.details.message,
            request_id=error.details.request_id,
            requested_change=label,
        )
    if result.status == 204 or result.success:
        return _verify_membership_removed(target, client, group_id, result.request_id, label)
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.FAILED,
        verification=VerificationState.NOT_APPLICABLE,
        safe_error="Role-assignable group membership removal failed.",
        request_id=result.request_id,
        requested_change=label,
    )
