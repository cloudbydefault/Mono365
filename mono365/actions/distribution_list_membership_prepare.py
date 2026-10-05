"""Build frozen Distribution List membership scope from live Exchange reads."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.actions.distribution_list_membership import (
    DIR_SYNCED_BLOCK_MESSAGE,
    DYNAMIC_GROUP_UNSUPPORTED,
    DistributionListGroup,
    DistributionListMembershipChangeKind,
    DistributionListMembershipMutation,
    DistributionListMembershipScope,
    DistributionListMembershipTarget,
    DistributionListUser,
    validate_add_remove_overlap,
)
from mono365.actions.shared_mailbox_delegation_prepare import (
    _delegate_identity_drift,
    _optional_text_match,
)
from mono365.exchange.discovery import (
    fetch_distribution_group,
    fetch_distribution_group_members,
    member_list_contains_user,
)
from mono365.exchange.distribution_group_permissions import (
    is_dynamic_distribution_group,
    is_supported_distribution_group,
)
from mono365.exchange.errors import ExchangeError
from mono365.exchange.session import ExchangeSessionService
from mono365.exchange.shared_mailbox_permissions import fetch_recipient


@dataclass(frozen=True, slots=True)
class DistributionListMembershipPrepareResult:
    scope: DistributionListMembershipScope | None
    block_message: str | None = None


def group_from_search_result(snapshot) -> DistributionListGroup:
    return DistributionListGroup(
        exchange_identity=snapshot.exchange_identity,
        display_name=snapshot.display_name,
        alias=getattr(snapshot, "alias", None),
        primary_smtp_address=snapshot.primary_smtp_address,
        external_directory_object_id=snapshot.external_directory_object_id,
        recipient_type_details=str(snapshot.recipient_type_details or ""),
        is_dir_synced=bool(getattr(snapshot, "is_dir_synced", False)),
    )


def user_from_exchange_delegate(person) -> DistributionListUser:
    return DistributionListUser(
        exchange_identity=person.exchange_identity,
        object_id=person.object_id,
        display_name=person.display_name,
        user_principal_name=person.user_principal_name,
        primary_smtp_address=person.primary_smtp_address,
    )


def build_distribution_list_membership_scope(
    exchange: ExchangeSessionService,
    *,
    tenant_id: str,
    graph_generation: int,
    add_groups: tuple[DistributionListGroup, ...] = (),
    remove_groups: tuple[DistributionListGroup, ...] = (),
    users: tuple[DistributionListUser, ...],
    groups: tuple[DistributionListGroup, ...] | None = None,
) -> DistributionListMembershipPrepareResult:
    if groups is not None and not add_groups:
        add_groups = groups
    if not add_groups and not remove_groups:
        return DistributionListMembershipPrepareResult(
            None, "Select at least one distribution list."
        )
    if not users:
        return DistributionListMembershipPrepareResult(None, "Select at least one user.")
    overlap = validate_add_remove_overlap(add_groups, remove_groups)
    if overlap:
        return DistributionListMembershipPrepareResult(None, overlap)
    if not exchange.verify_connection_active():
        return DistributionListMembershipPrepareResult(
            None, "Exchange Online is not connected."
        )
    if not exchange.ensure_connected_for_tenant(tenant_id):
        return DistributionListMembershipPrepareResult(
            None,
            "Exchange Online tenant binding no longer matches this workflow.",
        )
    worker = exchange.worker_client()
    epoch = exchange.lifecycle_epoch
    unique_add = _dedupe_groups(add_groups)
    unique_remove = _dedupe_groups(remove_groups)
    unique_users = _dedupe_users(users)
    frozen_users: list[DistributionListUser] | None = None
    members_by_group: dict[str, tuple] = {}
    frozen_add: list[DistributionListGroup] = []
    frozen_remove: list[DistributionListGroup] = []
    targets: list[DistributionListMembershipTarget] = []

    for selected, kind, frozen_bucket in (
        (unique_add, DistributionListMembershipChangeKind.ADD, frozen_add),
        (unique_remove, DistributionListMembershipChangeKind.REMOVE, frozen_remove),
    ):
        for group in selected:
            try:
                live_group = fetch_distribution_group(worker, group.exchange_identity)
            except ExchangeError as error:
                return DistributionListMembershipPrepareResult(None, error.message)
            if is_dynamic_distribution_group(
                live_group.recipient_type_details, is_dynamic=live_group.is_dynamic
            ):
                return DistributionListMembershipPrepareResult(
                    None, DYNAMIC_GROUP_UNSUPPORTED
                )
            if not is_supported_distribution_group(live_group.recipient_type_details):
                return DistributionListMembershipPrepareResult(
                    None,
                    f"“{group.display_name}” is not a supported distribution list.",
                )
            identity_error = _group_identity_drift(group, live_group)
            if identity_error:
                return DistributionListMembershipPrepareResult(None, identity_error)
            frozen_group = DistributionListGroup(
                exchange_identity=live_group.identity,
                display_name=live_group.display_name,
                alias=live_group.alias,
                primary_smtp_address=live_group.primary_smtp_address,
                external_directory_object_id=live_group.external_directory_object_id,
                recipient_type_details=str(live_group.recipient_type_details or ""),
                is_dir_synced=live_group.is_dir_synced,
            )
            frozen_bucket.append(frozen_group)
            group_block = (
                DIR_SYNCED_BLOCK_MESSAGE if frozen_group.is_dir_synced else None
            )
            group_key = frozen_group.exchange_identity.casefold()
            if group_key not in members_by_group:
                try:
                    members_by_group[group_key] = fetch_distribution_group_members(
                        worker, frozen_group.exchange_identity
                    )
                except ExchangeError as error:
                    return DistributionListMembershipPrepareResult(None, error.message)
            if frozen_users is None:
                resolved_users, user_error = _resolve_users(worker, unique_users)
                if user_error:
                    return DistributionListMembershipPrepareResult(None, user_error)
                frozen_users = list(resolved_users)
            for frozen_user in frozen_users:
                is_member = member_list_contains_user(
                    members_by_group[group_key],
                    user_object_id=frozen_user.object_id,
                    user_mail=frozen_user.primary_smtp_address
                    or frozen_user.user_principal_name,
                )
                targets.append(
                    DistributionListMembershipTarget(
                        group=frozen_group,
                        user=frozen_user,
                        change_kind=kind,
                        current_is_member=is_member,
                        block_reason=group_block,
                    )
                )
    if not targets:
        return DistributionListMembershipPrepareResult(
            None,
            "No distribution list/user pairs to review.",
        )
    mutations = build_membership_mutations(tuple(targets))
    scope = DistributionListMembershipScope(
        tenant_id=tenant_id,
        graph_generation=graph_generation,
        exchange_epoch=epoch,
        add_groups=tuple(frozen_add),
        remove_groups=tuple(frozen_remove),
        targets=tuple(targets),
        mutations=mutations,
    )
    return DistributionListMembershipPrepareResult(scope)


def build_membership_mutations(
    targets: tuple[DistributionListMembershipTarget, ...],
) -> tuple[DistributionListMembershipMutation, ...]:
    planned: list[DistributionListMembershipMutation] = []
    adds: list[DistributionListMembershipMutation] = []
    removes: list[DistributionListMembershipMutation] = []
    for target in targets:
        if target.block_reason:
            continue
        if target.change_kind is DistributionListMembershipChangeKind.ADD:
            if target.current_is_member:
                continue
            adds.append(
                DistributionListMembershipMutation(
                    group=target.group,
                    user=target.user,
                    change_kind=target.change_kind,
                )
            )
            continue
        if not target.current_is_member:
            continue
        removes.append(
            DistributionListMembershipMutation(
                group=target.group,
                user=target.user,
                change_kind=target.change_kind,
            )
        )
    planned.extend(adds)
    planned.extend(removes)
    return tuple(planned)


def _resolve_users(
    worker,
    users: tuple[DistributionListUser, ...],
) -> tuple[tuple[DistributionListUser, ...], str | None]:
    from mono365.actions.shared_mailbox_delegation import SharedMailboxDelegate

    resolved: list[DistributionListUser] = []
    for person in users:
        try:
            live_user = fetch_recipient(worker, person.exchange_identity)
        except ExchangeError as error:
            return (), error.message
        frozen_delegate_shape = SharedMailboxDelegate(
            exchange_identity=person.exchange_identity,
            object_id=person.object_id,
            display_name=person.display_name,
            user_principal_name=person.user_principal_name,
            primary_smtp_address=person.primary_smtp_address,
        )
        user_error = _delegate_identity_drift(frozen_delegate_shape, live_user)
        if user_error:
            return (), user_error
        resolved.append(
            DistributionListUser(
                exchange_identity=live_user.identity,
                object_id=person.object_id,
                display_name=person.display_name,
                user_principal_name=person.user_principal_name,
                primary_smtp_address=live_user.primary_smtp_address
                or person.primary_smtp_address,
            )
        )
    return tuple(resolved), None


def _dedupe_groups(
    groups: tuple[DistributionListGroup, ...],
) -> tuple[DistributionListGroup, ...]:
    seen: set[str] = set()
    unique: list[DistributionListGroup] = []
    for group in groups:
        key = (
            group.external_directory_object_id.casefold()
            if group.external_directory_object_id
            else group.exchange_identity.casefold()
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(group)
    return tuple(unique)


def _dedupe_users(
    users: tuple[DistributionListUser, ...],
) -> tuple[DistributionListUser, ...]:
    seen: set[str] = set()
    unique: list[DistributionListUser] = []
    for person in users:
        key = person.object_id.casefold()
        if key in seen:
            continue
        seen.add(key)
        unique.append(person)
    return tuple(unique)


def _group_identity_drift(frozen: DistributionListGroup, live) -> str | None:
    live_type = live.recipient_type_details or ""
    if live_type.casefold() != frozen.recipient_type_details.casefold():
        return "Distribution list type changed after selection."
    live_object_id = live.external_directory_object_id
    if frozen.external_directory_object_id and live_object_id:
        if frozen.external_directory_object_id.casefold() != live_object_id.casefold():
            return "Distribution list identity changed after selection."
    elif frozen.exchange_identity.casefold() != live.identity.casefold():
        return "Distribution list identity changed after selection."
    if not _optional_text_match(
        frozen.primary_smtp_address, live.primary_smtp_address
    ):
        return "Distribution list identity evidence changed after selection."
    return None
