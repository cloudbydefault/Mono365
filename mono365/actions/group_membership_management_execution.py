"""Execute frozen manage group memberships scope."""

from __future__ import annotations

from mono365.actions.group_membership_management import (
    GroupMembershipBackend,
    GroupMembershipChangeKind,
    GroupMembershipManagementItem,
    GroupMembershipManagementScope,
    requested_change_label,
    scope_requires_exchange,
)
from mono365.actions.operations_group_membership import (
    execute_add_graph_group_membership,
    execute_remove_graph_group_membership,
)
from mono365.actions.operations_offboarding_exchange import (
    execute_remove_exchange_group_membership,
)
from mono365.actions.operations_group_membership_exchange import (
    execute_manage_exchange_add_group_membership,
)
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget
from mono365.exchange.session import ExchangeSessionService
from mono365.graph.client import GraphClient
from mono365.graph.errors import GraphNotFoundError, GraphPermissionError
from mono365.graph.group_membership_read import read_classified_group_metadata
from mono365.graph.mutation import GraphMutationClient
from mono365.graph.users import GraphUsers
from mono365.tools.group_compare import GroupCopyEligibility, copy_eligibility_for_add


def execute_manage_group_memberships(
    target: ActionTarget,
    scope: GroupMembershipManagementScope,
    mutation: GraphMutationClient,
    users: GraphUsers,
    client: GraphClient,
    *,
    session_tenant_id: str,
    exchange: ExchangeSessionService | None = None,
) -> tuple[ActionTargetResult, ...]:
    if session_tenant_id.casefold() != scope.tenant_id.casefold():
        return _blocked_scope(target, scope, "Authenticated tenant does not match the frozen scope.")
    object_id = target.object_id
    if object_id is None:
        return _blocked_scope(target, scope, "User target is not resolved.")
    if not any(t.object_id.casefold() == object_id.casefold() for t in scope.targets):
        return _blocked_scope(target, scope, "User is not part of the frozen manage scope.")

    if scope_requires_exchange(scope):
        if exchange is None or not exchange.verify_connection_active():
            return _blocked_scope(
                target,
                scope,
                "Exchange Online is not connected. No memberships were modified.",
            )
        if not exchange.ensure_connected_for_tenant(scope.tenant_id):
            return _blocked_scope(
                target,
                scope,
                "Exchange Online tenant does not match the frozen scope.",
            )

    try:
        live = users.get(object_id)
    except GraphNotFoundError:
        return _blocked_scope(
            target,
            scope,
            "User is no longer available in the connected tenant.",
        )
    except GraphPermissionError as error:
        return _scope_results(
            target,
            scope,
            TargetOutcome.FAILED,
            error.details.message,
            request_id=error.details.request_id,
        )

    user_upn = live.user_principal_name or live.mail
    results: list[ActionTargetResult] = []
    for item in scope.add_items:
        results.append(
            _execute_item(
                target,
                item,
                mutation,
                client,
                exchange,
                scope,
                user_upn=user_upn,
            )
        )
    for item in scope.remove_items:
        results.append(
            _execute_item(
                target,
                item,
                mutation,
                client,
                exchange,
                scope,
                user_upn=user_upn,
            )
        )
    return tuple(results)


def _execute_item(
    target: ActionTarget,
    item: GroupMembershipManagementItem,
    mutation: GraphMutationClient,
    client: GraphClient,
    exchange: ExchangeSessionService | None,
    scope: GroupMembershipManagementScope,
    *,
    user_upn: str | None,
) -> ActionTargetResult:
    classified = read_classified_group_metadata(client, item.group_id)
    if classified is None:
        return _blocked_item(target, item, "Group metadata could not be verified.")
    if copy_eligibility_for_add(classified) not in {
        GroupCopyEligibility.GRAPH_COPYABLE,
        GroupCopyEligibility.EXCHANGE_MANAGED,
    }:
        return _blocked_item(target, item, "Group is no longer manageable.")
    if item.backend is GroupMembershipBackend.GRAPH:
        if item.change_kind is GroupMembershipChangeKind.ADD:
            return execute_add_graph_group_membership(target, item, mutation, client)
        return execute_remove_graph_group_membership(target, item, mutation, client)
    if exchange is None:
        return _blocked_item(target, item, "Exchange Online is not connected.")
    if item.change_kind is GroupMembershipChangeKind.ADD:
        return execute_manage_exchange_add_group_membership(
            target,
            item,
            exchange,
            frozen_tenant_id=scope.tenant_id,
            user_upn=user_upn,
        )
    return execute_remove_exchange_group_membership(
        target,
        exchange,
        frozen_graph_group_id=item.group_id,
        group_display_name=item.display_name,
        exchange_identity=item.exchange_primary_smtp,
        primary_smtp=item.exchange_primary_smtp,
        exchange_group_kind=item.exchange_group_kind,
        frozen_tenant_id=scope.tenant_id,
        user_object_id=target.object_id or "",
        user_upn=user_upn,
    )


def _blocked_item(
    target: ActionTarget,
    item: GroupMembershipManagementItem,
    message: str,
) -> ActionTargetResult:
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.BLOCKED,
        verification=VerificationState.NOT_APPLICABLE,
        requested_change=requested_change_label(item),
        safe_error=message,
    )


def _blocked_scope(
    target: ActionTarget,
    scope: GroupMembershipManagementScope,
    message: str,
) -> tuple[ActionTargetResult, ...]:
    return _scope_results(target, scope, TargetOutcome.BLOCKED, message)


def _scope_results(
    target: ActionTarget,
    scope: GroupMembershipManagementScope,
    outcome: TargetOutcome,
    message: str,
    *,
    request_id: str | None = None,
) -> tuple[ActionTargetResult, ...]:
    from mono365.actions.group_membership_management import all_scope_items

    return tuple(
        ActionTargetResult(
            target=target,
            outcome=outcome,
            verification=VerificationState.NOT_APPLICABLE,
            requested_change=requested_change_label(item),
            safe_error=message,
            request_id=request_id,
        )
        for item in all_scope_items(scope)
    )
