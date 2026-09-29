"""Execute frozen group membership copy scope (Graph and Exchange backends)."""

from __future__ import annotations

from mono365.actions.group_membership_copy import (
    GroupMembershipCopyBackend,
    GroupMembershipCopyItem,
    GroupMembershipCopyScope,
    requested_change_label,
    scope_requires_exchange,
)
from mono365.actions.operations_group_copy_exchange import execute_add_exchange_group_membership
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget
from mono365.exchange.session import ExchangeSessionService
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
    exchange: ExchangeSessionService | None = None,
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

    if scope_requires_exchange(scope):
        if exchange is None or not exchange.verify_connection_active():
            return _blocked_scope(
                target,
                scope,
                "Exchange Online is not connected. Connect Exchange Online before copying "
                "Exchange-managed memberships.",
            )
        if not exchange.ensure_connected_for_tenant(scope.tenant_id):
            return _blocked_scope(
                target,
                scope,
                "Exchange Online tenant does not match the frozen copy scope.",
            )

    try:
        source_live = users.get(scope.source_object_id)
        target_live = users.get(scope.target_object_id)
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

    source_upn = source_live.user_principal_name or source_live.mail
    target_upn = target_live.user_principal_name or target_live.mail

    results: list[ActionTargetResult] = []
    for item in scope.groups:
        classified = read_classified_group_metadata(client, item.group_id)
        if classified is None:
            results.append(
                _blocked_item(
                    target,
                    item,
                    "Group metadata could not be verified.",
                )
            )
            continue
        if item.backend is GroupMembershipCopyBackend.GRAPH:
            if copy_eligibility_for_add(classified) is not GroupCopyEligibility.GRAPH_COPYABLE:
                results.append(
                    _blocked_item(
                        target,
                        item,
                        "Group is no longer Graph-copyable.",
                    )
                )
                continue
            results.append(
                _execute_graph_item(
                    target,
                    item,
                    mutation,
                    client,
                    scope,
                )
            )
        else:
            if copy_eligibility_for_add(classified) is not GroupCopyEligibility.EXCHANGE_MANAGED:
                results.append(
                    _blocked_item(
                        target,
                        item,
                        "Group is no longer Exchange-managed.",
                    )
                )
                continue
            if classified.exchange_group_kind != item.exchange_group_kind:
                results.append(
                    _blocked_item(
                        target,
                        item,
                        "Exchange group type changed after preview.",
                    )
                )
                continue
            if exchange is None:
                results.append(
                    _blocked_item(
                        target,
                        item,
                        "Exchange Online is not connected.",
                    )
                )
                continue
            results.append(
                execute_add_exchange_group_membership(
                    target,
                    item,
                    exchange,
                    frozen_tenant_id=scope.tenant_id,
                    source_object_id=scope.source_object_id,
                    source_upn=source_upn,
                    target_upn=target_upn,
                )
            )
    return tuple(results)


def _execute_graph_item(
    target: ActionTarget,
    item: GroupMembershipCopyItem,
    mutation: GraphMutationClient,
    client: GraphClient,
    scope: GroupMembershipCopyScope,
) -> ActionTargetResult:
    label = requested_change_label(item)
    key = item.group_id.casefold()

    source_fresh = read_direct_group_membership_ids(client, scope.source_object_id)
    target_fresh = read_direct_group_membership_ids(client, scope.target_object_id)
    if not source_fresh.complete or not target_fresh.complete:
        return _blocked_item(
            target,
            item,
            "Direct membership state could not be verified immediately before this change.",
        )

    source_keys = {value.casefold() for value in source_fresh.group_ids}
    target_keys = {value.casefold() for value in target_fresh.group_ids}
    if key not in source_keys:
        return _blocked_item(
            target,
            item,
            "Source user is no longer a direct member of this group.",
        )
    if key in target_keys:
        return ActionTargetResult(
            target=target,
            outcome=TargetOutcome.NO_CHANGE,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change=label,
            pre_state="Direct membership already present",
        )
    return _execute_graph_post(
        target,
        item,
        mutation,
        client,
        scope.target_object_id,
    )


def _execute_graph_post(
    target: ActionTarget,
    item: GroupMembershipCopyItem,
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


def _blocked_item(target: ActionTarget, item: GroupMembershipCopyItem, message: str) -> ActionTargetResult:
    return _result(
        target,
        requested_change_label(item),
        TargetOutcome.BLOCKED,
        VerificationState.NOT_APPLICABLE,
        safe_error=message,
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
