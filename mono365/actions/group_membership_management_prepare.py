"""Build and validate frozen manage-group-memberships scope."""

from __future__ import annotations

from mono365.actions.group_membership_management import (
    GroupMembershipBackend,
    GroupMembershipChangeKind,
    GroupMembershipManagementItem,
    GroupMembershipManagementScope,
    GroupMembershipManagementTarget,
    GroupMembershipTargetPreview,
    dedupe_targets,
    item_from_classified,
    validate_mutual_exclusion,
)
from mono365.actions.group_membership_management_exchange_preview import (
    enrich_exchange_item_for_scope,
)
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
)
from mono365.graph.users import GraphUsers
from mono365.tools.group_compare import GroupCopyEligibility, copy_eligibility_for_add

_GRAPH_READ_ERRORS = (
    GraphNotFoundError,
    GraphPermissionError,
    GraphNetworkError,
    GraphRequestError,
)


def build_group_membership_management_scope(
    *,
    tenant_id: str,
    users: GraphUsers,
    client: GraphClient,
    targets: tuple[GroupMembershipManagementTarget, ...],
    add_group_ids: tuple[str, ...],
    remove_group_ids: tuple[str, ...],
    exchange: ExchangeSessionService | None,
) -> GroupMembershipManagementScope:
    validate_mutual_exclusion(
        frozenset(add_group_ids),
        frozenset(remove_group_ids),
    )
    if not add_group_ids and not remove_group_ids:
        raise ValueError("Select at least one group to add or remove.")
    if not targets:
        raise ValueError("Select at least one user target.")

    unique_targets = dedupe_targets(targets)
    refreshed_targets = _refresh_targets(users, unique_targets)

    add_items = _items_for_ids(
        client,
        add_group_ids,
        change_kind=GroupMembershipChangeKind.ADD,
        exchange=exchange,
        tenant_id=tenant_id,
    )
    remove_items = _items_for_ids(
        client,
        remove_group_ids,
        change_kind=GroupMembershipChangeKind.REMOVE,
        exchange=exchange,
        tenant_id=tenant_id,
    )
    target_previews = _build_target_previews(
        client,
        refreshed_targets,
        add_items,
        remove_items,
    )
    scope = GroupMembershipManagementScope(
        tenant_id=tenant_id,
        targets=refreshed_targets,
        add_items=add_items,
        remove_items=remove_items,
        target_previews=target_previews,
    )
    _validate_membership_reads(client, refreshed_targets)
    return scope


def scope_requires_exchange(scope: GroupMembershipManagementScope) -> bool:
    from mono365.actions.group_membership_management import scope_requires_exchange as _req

    return _req(scope)


def _refresh_targets(
    users: GraphUsers,
    targets: tuple[GroupMembershipManagementTarget, ...],
) -> tuple[GroupMembershipManagementTarget, ...]:
    refreshed: list[GroupMembershipManagementTarget] = []
    for target in targets:
        try:
            live = users.get(target.object_id)
        except GraphNotFoundError:
            raise ValueError(
                f"User {target.display_name} is no longer available in the tenant."
            ) from None
        except GraphPermissionError as error:
            raise ValueError(error.details.message) from None
        except GraphNetworkError as error:
            message = error.details.message or (
                "Could not verify target users before preparing membership changes."
            )
            raise ValueError(message) from None
        except GraphRequestError as error:
            raise ValueError(error.details.message) from None
        refreshed.append(
            GroupMembershipManagementTarget(
                object_id=live.id,
                display_name=live.display_name or target.display_name,
                user_principal_name=live.user_principal_name
                or live.mail
                or target.user_principal_name,
            )
        )
    return tuple(refreshed)


def _items_for_ids(
    client: GraphClient,
    group_ids: tuple[str, ...],
    *,
    change_kind: GroupMembershipChangeKind,
    exchange: ExchangeSessionService | None,
    tenant_id: str,
) -> tuple[GroupMembershipManagementItem, ...]:
    items: list[GroupMembershipManagementItem] = []
    for group_id in group_ids:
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
        item = item_from_classified(classified, change_kind=change_kind)
        if item.backend is GroupMembershipBackend.EXCHANGE:
            if exchange is None:
                raise ValueError(
                    "Connect Exchange Online in Settings before managing Exchange groups."
                )
            item = enrich_exchange_item_for_scope(
                item,
                exchange=exchange,
                tenant_id=tenant_id,
            )
        items.append(item)
    return tuple(items)


def _build_target_previews(
    client: GraphClient,
    targets: tuple[GroupMembershipManagementTarget, ...],
    add_items: tuple[GroupMembershipManagementItem, ...],
    remove_items: tuple[GroupMembershipManagementItem, ...],
) -> tuple[GroupMembershipTargetPreview, ...]:
    previews: list[GroupMembershipTargetPreview] = []
    for target in targets:
        read = read_direct_group_membership_ids(client, target.object_id)
        if not read.complete:
            raise ValueError(
                "Direct group membership discovery is incomplete for one or more users."
            )
        member_ids = {value.casefold() for value in read.group_ids}
        add_missing = 0
        add_already = 0
        for item in add_items:
            if item.group_id.casefold() in member_ids:
                add_already += 1
            else:
                add_missing += 1
        remove_member = 0
        remove_missing = 0
        for item in remove_items:
            if item.group_id.casefold() in member_ids:
                remove_member += 1
            else:
                remove_missing += 1
        previews.append(
            GroupMembershipTargetPreview(
                object_id=target.object_id,
                display_name=target.display_name,
                add_missing=add_missing,
                add_already_member=add_already,
                remove_member=remove_member,
                remove_already_missing=remove_missing,
            )
        )
    return tuple(previews)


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
