"""Build frozen distribution list delegation scope from live Exchange reads."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.actions.distribution_group_delegation import (
    DYNAMIC_GROUP_UNSUPPORTED,
    DistributionGroupDelegationGroup,
    DistributionGroupDelegationScope,
    DistributionGroupDelegationTarget,
    DistributionGroupExecutionStep,
    DistributionGroupMembershipMutation,
    ExchangeDelegationResourceKind,
)
from mono365.actions.shared_mailbox_delegation import (
    ExchangePermissionKind,
    ExchangePermissionOperation,
    SharedMailboxDelegate,
    SharedMailboxPermissionChange,
)
from mono365.actions.shared_mailbox_delegation_classify import classify_permission_change
from mono365.actions.shared_mailbox_delegation_prepare import (
    _delegate_identity_drift,
    _dedupe_delegates,
    _optional_text_match,
)
from mono365.exchange.discovery import (
    fetch_distribution_group,
    fetch_distribution_group_members,
    member_list_contains_user,
)
from mono365.exchange.distribution_group_permissions import (
    fetch_distribution_group_send_on_behalf_delegates,
    is_dynamic_distribution_group,
    is_supported_distribution_group,
)
from mono365.exchange.errors import ExchangeError
from mono365.exchange.session import ExchangeSessionService
from mono365.exchange.shared_mailbox_permissions import (
    fetch_recipient_send_as_trustees,
    permission_list_contains_delegate,
)


@dataclass(frozen=True, slots=True)
class DistributionGroupPrepareResult:
    scope: DistributionGroupDelegationScope | None
    block_message: str | None = None


def group_from_search_result(snapshot) -> DistributionGroupDelegationGroup:
    return DistributionGroupDelegationGroup(
        exchange_identity=snapshot.exchange_identity,
        display_name=snapshot.display_name,
        alias=getattr(snapshot, "alias", None),
        primary_smtp_address=snapshot.primary_smtp_address,
        external_directory_object_id=snapshot.external_directory_object_id,
        recipient_type_details=str(snapshot.recipient_type_details or ""),
        is_dir_synced=bool(getattr(snapshot, "is_dir_synced", False)),
    )


def build_distribution_group_delegation_scope(
    exchange: ExchangeSessionService,
    *,
    tenant_id: str,
    graph_generation: int,
    groups: tuple[DistributionGroupDelegationGroup, ...],
    delegates: tuple[SharedMailboxDelegate, ...],
    requested_by_pair: dict[
        tuple[str, str],
        tuple[SharedMailboxPermissionChange, SharedMailboxPermissionChange],
    ],
    add_delegates_as_members: bool = False,
) -> DistributionGroupPrepareResult:
    if not groups:
        return DistributionGroupPrepareResult(None, "Select at least one distribution list.")
    if not delegates:
        return DistributionGroupPrepareResult(None, "Select at least one delegate.")
    if not exchange.verify_connection_active():
        return DistributionGroupPrepareResult(None, "Exchange Online is not connected.")
    if not exchange.ensure_connected_for_tenant(tenant_id):
        return DistributionGroupPrepareResult(
            None,
            "Exchange Online tenant binding no longer matches this workflow.",
        )
    worker = exchange.worker_client()
    epoch = exchange.lifecycle_epoch
    unique_groups = _dedupe_groups(groups)
    unique_delegates = _dedupe_delegates(delegates)
    targets: list[DistributionGroupDelegationTarget] = []
    members_by_group: dict[str, tuple] = {}
    for group in unique_groups:
        try:
            live_group = fetch_distribution_group(worker, group.exchange_identity)
        except ExchangeError as error:
            return DistributionGroupPrepareResult(None, error.message)
        if is_dynamic_distribution_group(
            live_group.recipient_type_details, is_dynamic=live_group.is_dynamic
        ):
            return DistributionGroupPrepareResult(None, DYNAMIC_GROUP_UNSUPPORTED)
        if not is_supported_distribution_group(live_group.recipient_type_details):
            return DistributionGroupPrepareResult(
                None,
                f"“{group.display_name}” is not a supported distribution list.",
            )
        identity_error = _group_identity_drift(group, live_group)
        if identity_error:
            return DistributionGroupPrepareResult(None, identity_error)
        frozen_group = DistributionGroupDelegationGroup(
            exchange_identity=live_group.identity,
            display_name=live_group.display_name,
            alias=live_group.alias,
            primary_smtp_address=live_group.primary_smtp_address,
            external_directory_object_id=live_group.external_directory_object_id,
            recipient_type_details=str(live_group.recipient_type_details or ""),
            is_dir_synced=live_group.is_dir_synced,
        )
        try:
            send_as = fetch_recipient_send_as_trustees(
                worker, frozen_group.exchange_identity
            )
            send_on_behalf = fetch_distribution_group_send_on_behalf_delegates(
                worker, frozen_group.exchange_identity
            )
        except ExchangeError as error:
            return DistributionGroupPrepareResult(None, error.message)
        for delegate in unique_delegates:
            from mono365.exchange.shared_mailbox_permissions import fetch_recipient

            try:
                live_delegate = fetch_recipient(worker, delegate.exchange_identity)
            except ExchangeError as error:
                return DistributionGroupPrepareResult(None, error.message)
            delegate_error = _delegate_identity_drift(delegate, live_delegate)
            if delegate_error:
                return DistributionGroupPrepareResult(None, delegate_error)
            frozen_delegate = SharedMailboxDelegate(
                exchange_identity=live_delegate.identity,
                object_id=delegate.object_id,
                display_name=delegate.display_name,
                user_principal_name=delegate.user_principal_name,
                primary_smtp_address=live_delegate.primary_smtp_address
                or delegate.primary_smtp_address,
            )
            key = (
                group.exchange_identity.casefold(),
                delegate.object_id.casefold(),
            )
            changes = requested_by_pair.get(key)
            if changes is None:
                continue
            if any(
                change.permission is ExchangePermissionKind.FULL_ACCESS
                for change in changes
            ):
                return DistributionGroupPrepareResult(
                    None,
                    "Full Access is not supported for distribution lists.",
                )
            has_send_as = permission_list_contains_delegate(
                send_as,
                delegate_exchange_identity=frozen_delegate.exchange_identity,
                delegate_object_id=frozen_delegate.object_id,
                delegate_primary_smtp=frozen_delegate.primary_smtp_address,
            )
            has_behalf = permission_list_contains_delegate(
                send_on_behalf,
                delegate_exchange_identity=frozen_delegate.exchange_identity,
                delegate_object_id=frozen_delegate.object_id,
                delegate_primary_smtp=frozen_delegate.primary_smtp_address,
            )
            is_member = False
            if add_delegates_as_members and any(
                change.operation is ExchangePermissionOperation.GRANT
                for change in changes
            ):
                group_key = frozen_group.exchange_identity.casefold()
                if group_key not in members_by_group:
                    try:
                        members_by_group[group_key] = fetch_distribution_group_members(
                            worker, frozen_group.exchange_identity
                        )
                    except ExchangeError as error:
                        return DistributionGroupPrepareResult(None, error.message)
                is_member = member_list_contains_user(
                    members_by_group[group_key],
                    user_object_id=frozen_delegate.object_id,
                    user_mail=frozen_delegate.primary_smtp_address
                    or frozen_delegate.user_principal_name,
                )
            targets.append(
                DistributionGroupDelegationTarget(
                    group=frozen_group,
                    delegate=frozen_delegate,
                    current_send_as=has_send_as,
                    current_send_on_behalf=has_behalf,
                    current_is_member=is_member,
                    requested_changes=changes,
                )
            )
    if not targets:
        return DistributionGroupPrepareResult(
            None,
            "No distribution list/delegate pairs to review.",
        )
    if not any(
        change.operation is not ExchangePermissionOperation.NO_CHANGE
        for target in targets
        for change in target.requested_changes
    ):
        return DistributionGroupPrepareResult(
            None,
            "Select at least one permission change other than No change.",
        )
    mutations = build_dl_scope_mutations(tuple(targets))
    membership_mutations = build_dl_membership_mutations(
        tuple(targets),
        add_delegates_as_members=add_delegates_as_members,
    )
    if not mutations and not membership_mutations:
        return DistributionGroupPrepareResult(
            None,
            "All selected changes are already satisfied in Exchange.",
        )
    execution_steps = build_dl_execution_steps(
        tuple(targets),
        membership_mutations,
        mutations,
    )
    scope = DistributionGroupDelegationScope(
        tenant_id=tenant_id,
        graph_generation=graph_generation,
        exchange_epoch=epoch,
        resource_kind=ExchangeDelegationResourceKind.DISTRIBUTION_LIST,
        add_delegates_as_members=add_delegates_as_members,
        targets=tuple(targets),
        mutations=mutations,
        membership_mutations=membership_mutations,
        execution_steps=execution_steps,
    )
    return DistributionGroupPrepareResult(scope)


def build_dl_mutations_for_target(target: DistributionGroupDelegationTarget):
    from mono365.actions.distribution_group_delegation import (
        DistributionGroupDelegationMutation,
    )

    mutations: list[DistributionGroupDelegationMutation] = []
    current_by_permission = {
        ExchangePermissionKind.SEND_AS: target.current_send_as,
        ExchangePermissionKind.SEND_ON_BEHALF: target.current_send_on_behalf,
    }
    for change in target.requested_changes:
        if change.permission is ExchangePermissionKind.FULL_ACCESS:
            continue
        current = current_by_permission[change.permission]
        effective, _ = classify_permission_change(
            change.permission,
            change.operation,
            currently_granted=current,
            auto_mapping=False,
        )
        if effective is ExchangePermissionOperation.NO_CHANGE:
            continue
        mutations.append(
            DistributionGroupDelegationMutation(
                group=target.group,
                delegate=target.delegate,
                permission=change.permission,
                operation=effective,
            )
        )
    return tuple(mutations)


def build_dl_scope_mutations(targets: tuple[DistributionGroupDelegationTarget, ...]):
    from mono365.actions.distribution_group_delegation import (
        DistributionGroupDelegationMutation,
    )

    ordered: list[DistributionGroupDelegationMutation] = []
    permission_order = (
        ExchangePermissionKind.SEND_AS,
        ExchangePermissionKind.SEND_ON_BEHALF,
    )
    for target in targets:
        by_permission = {
            mutation.permission: mutation
            for mutation in build_dl_mutations_for_target(target)
        }
        for permission in permission_order:
            mutation = by_permission.get(permission)
            if mutation is not None:
                ordered.append(mutation)
    return tuple(ordered)


def target_pair_has_grant_mutation(
    target: DistributionGroupDelegationTarget,
) -> bool:
    return any(
        mutation.operation is ExchangePermissionOperation.GRANT
        for mutation in build_dl_mutations_for_target(target)
    )


def build_dl_membership_mutations(
    targets: tuple[DistributionGroupDelegationTarget, ...],
    *,
    add_delegates_as_members: bool,
) -> tuple[DistributionGroupMembershipMutation, ...]:
    if not add_delegates_as_members:
        return ()
    planned: list[DistributionGroupMembershipMutation] = []
    for target in targets:
        if not target_pair_has_grant_mutation(target):
            continue
        if target.current_is_member:
            continue
        if target.group.is_dir_synced:
            continue
        planned.append(
            DistributionGroupMembershipMutation(
                group=target.group,
                delegate=target.delegate,
            )
        )
    return tuple(planned)


def build_dl_execution_steps(
    targets: tuple[DistributionGroupDelegationTarget, ...],
    membership_mutations: tuple[DistributionGroupMembershipMutation, ...],
    permission_mutations: tuple,
) -> tuple[DistributionGroupExecutionStep, ...]:
    membership_by_pair = {
        (
            item.group.exchange_identity.casefold(),
            item.delegate.object_id.casefold(),
        ): item
        for item in membership_mutations
    }
    permissions_by_pair: dict[tuple[str, str], list] = {}
    permission_order = (
        ExchangePermissionKind.SEND_AS,
        ExchangePermissionKind.SEND_ON_BEHALF,
    )
    for mutation in permission_mutations:
        key = (
            mutation.group.exchange_identity.casefold(),
            mutation.delegate.object_id.casefold(),
        )
        permissions_by_pair.setdefault(key, []).append(mutation)
    steps: list[DistributionGroupExecutionStep] = []
    for target in targets:
        key = (
            target.group.exchange_identity.casefold(),
            target.delegate.object_id.casefold(),
        )
        membership = membership_by_pair.get(key)
        if membership is not None:
            steps.append(
                DistributionGroupExecutionStep(
                    kind="membership",
                    membership=membership,
                )
            )
        by_permission = {
            mutation.permission: mutation
            for mutation in permissions_by_pair.get(key, [])
        }
        for permission in permission_order:
            mutation = by_permission.get(permission)
            if mutation is not None:
                steps.append(
                    DistributionGroupExecutionStep(
                        kind="permission",
                        permission=mutation,
                    )
                )
    return tuple(steps)


def _dedupe_groups(
    groups: tuple[DistributionGroupDelegationGroup, ...],
) -> tuple[DistributionGroupDelegationGroup, ...]:
    seen: set[str] = set()
    unique: list[DistributionGroupDelegationGroup] = []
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


def _group_identity_drift(frozen: DistributionGroupDelegationGroup, live) -> str | None:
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
