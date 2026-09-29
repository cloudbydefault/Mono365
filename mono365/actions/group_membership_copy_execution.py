"""Execute frozen Graph group membership copy scope."""

from __future__ import annotations

from mono365.actions.group_membership_copy import (
    GroupMembershipCopyScope,
    requested_change_label,
)
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget
from mono365.graph.client import GraphClient
from mono365.graph.errors import (
    GraphNetworkError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.group_membership_read import (
    read_classified_group_metadata,
    read_direct_group_membership_ids,
    read_direct_group_memberships,
)
from mono365.graph.mutation import GraphMutationClient
from mono365.graph.users import GraphUsers
from mono365.tools.group_compare import GroupCopyEligibility, copy_eligibility_for_add


def execute_copy_group_memberships(
    target: ActionTarget,
    scope: GroupMembershipCopyScope,
    mutation: GraphMutationClient,
    users: GraphUsers,
    client: GraphClient,
    *,
    session_tenant_id: str,
) -> tuple[ActionTargetResult, ...]:
    if session_tenant_id.casefold() != scope.tenant_id.casefold():
        return _blocked_scope(
            target,
            scope,
            "Authenticated tenant does not match the frozen copy scope.",
        )

    target_id = target.object_id
    if target_id is None or target_id.casefold() != scope.target_object_id.casefold():
        return _blocked_scope(
            target,
            scope,
            "Action target does not match the frozen copy scope.",
        )

    if scope.source_object_id.casefold() == scope.target_object_id.casefold():
        return _blocked_scope(
            target,
            scope,
            "Source and target users must differ.",
        )

    try:
        users.get(scope.source_object_id)
        users.get(scope.target_object_id)
    except GraphNotFoundError:
        return _blocked_scope(
            target,
            scope,
            "Source or target user is no longer available in the connected tenant.",
        )
    except GraphPermissionError as error:
        return _scope_results(
            target,
            scope,
            TargetOutcome.FAILED,
            error.details.message,
            request_id=error.details.request_id,
        )
    except GraphNetworkError as error:
        return _blocked_scope(
            target,
            scope,
            error.details.message
            or "Could not verify source or target user before copying memberships.",
        )
    except GraphRequestError as error:
        return _scope_results(
            target,
            scope,
            TargetOutcome.FAILED,
            error.details.message,
            request_id=error.details.request_id,
        )

    source_read = read_direct_group_memberships(client, scope.source_object_id)
    target_read = read_direct_group_memberships(client, scope.target_object_id)
    if not (
        source_read.membership_complete
        and source_read.metadata_complete
        and target_read.membership_complete
        and target_read.metadata_complete
    ):
        return _blocked_scope(
            target,
            scope,
            "Direct membership discovery is incomplete; no memberships were modified.",
        )

    results: list[ActionTargetResult] = []
    for item in scope.groups:
        label = requested_change_label(item)
        key = item.group_id.casefold()
        classified = read_classified_group_metadata(client, item.group_id)
        if classified is None:
            results.append(
                _result(
                    target,
                    label,
                    TargetOutcome.BLOCKED,
                    VerificationState.NOT_APPLICABLE,
                    safe_error="Group metadata could not be verified.",
                )
            )
            continue
        if copy_eligibility_for_add(classified) is not GroupCopyEligibility.GRAPH_COPYABLE:
            results.append(
                _result(
                    target,
                    label,
                    TargetOutcome.BLOCKED,
                    VerificationState.NOT_APPLICABLE,
                    safe_error="Group is no longer Graph-copyable.",
                )
            )
            continue

        source_fresh = read_direct_group_membership_ids(client, scope.source_object_id)
        target_fresh = read_direct_group_membership_ids(client, scope.target_object_id)
        if not source_fresh.complete or not target_fresh.complete:
            results.append(
                _result(
                    target,
                    label,
                    TargetOutcome.BLOCKED,
                    VerificationState.NOT_APPLICABLE,
                    safe_error=(
                        "Direct membership state could not be verified immediately "
                        "before this change."
                    ),
                )
            )
            continue

        source_keys = {value.casefold() for value in source_fresh.group_ids}
        target_keys = {value.casefold() for value in target_fresh.group_ids}
        if key not in source_keys:
            results.append(
                _result(
                    target,
                    label,
                    TargetOutcome.BLOCKED,
                    VerificationState.NOT_APPLICABLE,
                    safe_error="Source user is no longer a direct member of this group.",
                )
            )
            continue
        if key in target_keys:
            results.append(
                _result(
                    target,
                    label,
                    TargetOutcome.NO_CHANGE,
                    VerificationState.NOT_APPLICABLE,
                    pre_state="Direct membership already present",
                )
            )
            continue
        results.append(
            _execute_single_add(
                target,
                item,
                mutation,
                client,
                scope.target_object_id,
            )
        )
    return tuple(results)


def _execute_single_add(
    target: ActionTarget,
    item,
    mutation: GraphMutationClient,
    client: GraphClient,
    target_object_id: str,
) -> ActionTargetResult:
    label = requested_change_label(item)
    try:
        result = mutation.add_group_member_reference(item.group_id, target_object_id)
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
        return _verify_after_ambiguous_post(
            target,
            label,
            client,
            target_object_id,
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
    return _verify_membership(
        target,
        label,
        client,
        target_object_id,
        item.group_id,
        request_id=result.request_id,
    )


def _verify_after_ambiguous_post(
    target: ActionTarget,
    label: str,
    client: GraphClient,
    target_object_id: str,
    group_id: str,
) -> ActionTargetResult:
    verified = _verify_membership(
        target,
        label,
        client,
        target_object_id,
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


def _verify_membership(
    target: ActionTarget,
    label: str,
    client: GraphClient,
    target_object_id: str,
    group_id: str,
    *,
    request_id: str | None,
) -> ActionTargetResult:
    read = read_direct_group_membership_ids(client, target_object_id)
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


def _blocked_scope(
    target: ActionTarget,
    scope: GroupMembershipCopyScope,
    message: str,
) -> tuple[ActionTargetResult, ...]:
    return _scope_results(target, scope, TargetOutcome.BLOCKED, message)


def _scope_results(
    target: ActionTarget,
    scope: GroupMembershipCopyScope,
    outcome: TargetOutcome,
    message: str,
    *,
    request_id: str | None = None,
) -> tuple[ActionTargetResult, ...]:
    return tuple(
        _result(
            target,
            requested_change_label(item),
            outcome,
            VerificationState.NOT_APPLICABLE,
            safe_error=message,
            request_id=request_id,
        )
        for item in scope.groups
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
