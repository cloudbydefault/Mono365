"""Build and validate frozen manage-group-memberships scope."""

from __future__ import annotations

from mono365.actions.group_membership_management import (
    GroupMembershipChangeKind,
    GroupMembershipManagementItem,
    GroupMembershipManagementScope,
    GroupMembershipManagementTarget,
    dedupe_targets,
    item_from_classified,
    validate_mutual_exclusion,
)
from mono365.actions.offboarding_exchange import exchange_cleanup_available
from mono365.exchange.session import ExchangeSessionService
from mono365.graph.client import GraphClient
from mono365.graph.errors import GraphNotFoundError
from mono365.graph.group_membership_read import (
    read_classified_group_metadata,
    read_direct_group_membership_ids,
)
from mono365.graph.users import GraphUsers
from mono365.tools.group_compare import GroupCopyEligibility, copy_eligibility_for_add


def build_group_membership_management_scope(
    *,
    tenant_id: str,
    users: GraphUsers,
    client: GraphClient,
    targets: tuple[GroupMembershipManagementTarget, ...],
    add_group_ids: frozenset[str],
    remove_group_ids: frozenset[str],
    exchange: ExchangeSessionService | None,
) -> GroupMembershipManagementScope:
    validate_mutual_exclusion(add_group_ids, remove_group_ids)
    if not add_group_ids and not remove_group_ids:
        raise ValueError("Select at least one group to add or remove.")
    if not targets:
        raise ValueError("Select at least one user target.")

    unique_targets = dedupe_targets(targets)
    for target in unique_targets:
        try:
            users.get(target.object_id)
        except GraphNotFoundError:
            raise ValueError(
                f"User {target.display_name} is no longer available in the tenant."
            ) from None

    add_items = _items_for_ids(
        client,
        add_group_ids,
        change_kind=GroupMembershipChangeKind.ADD,
    )
    remove_items = _items_for_ids(
        client,
        remove_group_ids,
        change_kind=GroupMembershipChangeKind.REMOVE,
    )
    scope = GroupMembershipManagementScope(
        tenant_id=tenant_id,
        targets=unique_targets,
        add_items=add_items,
        remove_items=remove_items,
    )
    _validate_membership_reads(client, unique_targets)
    if scope_requires_exchange(scope):
        if exchange is None or not exchange_cleanup_available(exchange, tenant_id):
            raise ValueError(
                "Connect Exchange Online in Settings before managing Exchange groups."
            )
    return scope


def scope_requires_exchange(scope: GroupMembershipManagementScope) -> bool:
    from mono365.actions.group_membership_management import scope_requires_exchange as _req

    return _req(scope)


def _items_for_ids(
    client: GraphClient,
    group_ids: frozenset[str],
    *,
    change_kind: GroupMembershipChangeKind,
) -> tuple[GroupMembershipManagementItem, ...]:
    items: list[GroupMembershipManagementItem] = []
    for group_id in sorted(group_ids, key=str.casefold):
        classified = read_classified_group_metadata(client, group_id)
        if classified is None:
            raise ValueError("A selected group is no longer available.")
        if copy_eligibility_for_add(classified) not in {
            GroupCopyEligibility.GRAPH_COPYABLE,
            GroupCopyEligibility.EXCHANGE_MANAGED,
        }:
            raise ValueError(
                f"Group “{classified.display_name}” is no longer manageable."
            )
        items.append(item_from_classified(classified, change_kind=change_kind))
    return tuple(items)


def _validate_membership_reads(
    client: GraphClient,
    targets: tuple[GroupMembershipManagementTarget, ...],
) -> None:
    for target in targets:
        read = read_direct_group_membership_ids(client, target.object_id)
        if not read.complete:
            raise ValueError(
                "Direct group membership discovery is incomplete for one or more users."
            )
