"""Global execution gate and backend invariants for manage memberships."""

from __future__ import annotations

from mono365.actions.group_membership_management import (
    GroupMembershipBackend,
    GroupMembershipManagementItem,
    GroupMembershipManagementScope,
    all_scope_items,
)
from mono365.actions.offboarding_inventory import GroupMembershipAction
from mono365.actions.targets import ActionTarget
from mono365.exchange.discovery import fetch_distribution_group
from mono365.exchange.errors import ExchangeError
from mono365.exchange.group_validation import validate_exchange_group_for_membership_change
from mono365.exchange.session import ExchangeSessionService
from mono365.graph.client import GraphClient
from mono365.graph.errors import (
    GraphNetworkError,
    GraphNotConnectedError,
    GraphNotFoundError,
    GraphPermissionError,
    GraphRequestError,
)
from mono365.graph.group_membership_read import read_classified_group_metadata
from mono365.graph.users import GraphUsers
from mono365.tools.group_compare import GroupCopyEligibility, copy_eligibility_for_add


_GRAPH_ERRORS = (
    GraphNotConnectedError,
    GraphPermissionError,
    GraphNetworkError,
    GraphRequestError,
)


def frozen_backend_matches_classification(
    item: GroupMembershipManagementItem,
    classified,
) -> bool:
    eligibility = copy_eligibility_for_add(classified)
    if item.backend is GroupMembershipBackend.GRAPH:
        return eligibility is GroupCopyEligibility.GRAPH_COPYABLE
    if item.backend is GroupMembershipBackend.EXCHANGE:
        return eligibility is GroupCopyEligibility.EXCHANGE_MANAGED
    return False


def run_global_execution_gate(
    scope: GroupMembershipManagementScope,
    targets: tuple[ActionTarget, ...],
    users: GraphUsers,
    client: GraphClient,
    *,
    session_tenant_id: str,
    exchange: ExchangeSessionService | None,
) -> str | None:
    """Return a safe block message, or None if mutations may begin."""
    if session_tenant_id.casefold() != scope.tenant_id.casefold():
        return "Authenticated tenant does not match the frozen manage scope."

    scope_user_ids = {value.object_id.casefold() for value in scope.targets}
    for action_target in targets:
        object_id = action_target.object_id
        if object_id is None or object_id.casefold() not in scope_user_ids:
            return "Action target does not match the frozen manage scope."
        try:
            live = users.get(object_id)
        except GraphNotFoundError:
            return "A target user is no longer available in the connected tenant."
        except _GRAPH_ERRORS as error:
            if isinstance(error, GraphPermissionError):
                return error.details.message
            if isinstance(error, GraphRequestError):
                return error.details.message
            if isinstance(error, GraphNetworkError):
                return (
                    error.details.message
                    or "Could not verify target users before membership changes."
                )
            return str(error)
        if live.id.casefold() != object_id.casefold():
            return "A target user's object ID changed before execution."

    for item in all_scope_items(scope):
        classified = read_classified_group_metadata(client, item.group_id)
        if classified is None:
            return "A selected group is no longer available."
        if classified.is_role_assignable:
            return "A selected group is role-assignable and cannot be managed here."
        if classified.action is GroupMembershipAction.PROTECTED:
            reason = classified.protection_reason or "protected"
            return f"A selected group is no longer manageable ({reason})."
        if not frozen_backend_matches_classification(item, classified):
            return (
                "A selected group's management backend changed after preview. "
                "No memberships were modified."
            )
        if item.backend is GroupMembershipBackend.GRAPH:
            if copy_eligibility_for_add(classified) is not GroupCopyEligibility.GRAPH_COPYABLE:
                return "A selected Graph group is no longer manageable."

    needs_exchange = any(
        item.backend is GroupMembershipBackend.EXCHANGE for item in all_scope_items(scope)
    )
    if needs_exchange:
        if exchange is None or not exchange.verify_connection_active():
            return (
                "Exchange Online is not connected. No memberships were modified."
            )
        if not exchange.ensure_connected_for_tenant(scope.tenant_id):
            return (
                "Exchange Online tenant does not match the frozen scope. "
                "No memberships were modified."
            )
        worker = exchange.worker_client()
        for item in all_scope_items(scope):
            if item.backend is not GroupMembershipBackend.EXCHANGE:
                continue
            identity = item.exchange_canonical_identity or item.exchange_primary_smtp
            if not identity:
                return "An Exchange group has no usable identity for validation."
            try:
                snapshot = fetch_distribution_group(worker, identity)
            except ExchangeError as error:
                return error.message
            block = validate_exchange_group_for_membership_change(
                snapshot,
                frozen_graph_group_id=item.group_id,
                frozen_exchange_kind=item.exchange_group_kind,
            )
            if block:
                return block
    return None
