"""Classify requested permission changes against live Exchange state."""

from __future__ import annotations

from mono365.actions.shared_mailbox_delegation import (
    ExchangePermissionKind,
    ExchangePermissionOperation,
    SharedMailboxDelegationMailbox,
    SharedMailboxDelegationMutation,
    SharedMailboxDelegationTarget,
    SharedMailboxDelegate,
    SharedMailboxPermissionChange,
)


def classify_permission_change(
    permission: ExchangePermissionKind,
    requested: ExchangePermissionOperation,
    *,
    currently_granted: bool,
    auto_mapping: bool,
) -> tuple[ExchangePermissionOperation, SharedMailboxDelegationMutation | None]:
    if requested is ExchangePermissionOperation.NO_CHANGE:
        return ExchangePermissionOperation.NO_CHANGE, None
    if requested is ExchangePermissionOperation.GRANT:
        if currently_granted:
            return ExchangePermissionOperation.NO_CHANGE, None
        return requested, None
    if requested is ExchangePermissionOperation.REMOVE:
        if not currently_granted:
            return ExchangePermissionOperation.NO_CHANGE, None
        return requested, None
    return ExchangePermissionOperation.NO_CHANGE, None


def build_mutations_for_target(
    target: SharedMailboxDelegationTarget,
) -> tuple[SharedMailboxDelegationMutation, ...]:
    mutations: list[SharedMailboxDelegationMutation] = []
    current_by_permission = {
        ExchangePermissionKind.FULL_ACCESS: target.current_full_access,
        ExchangePermissionKind.SEND_AS: target.current_send_as,
        ExchangePermissionKind.SEND_ON_BEHALF: target.current_send_on_behalf,
    }
    for change in target.requested_changes:
        current = current_by_permission[change.permission]
        effective, _ = classify_permission_change(
            change.permission,
            change.operation,
            currently_granted=current,
            auto_mapping=change.auto_mapping,
        )
        if effective is ExchangePermissionOperation.NO_CHANGE:
            continue
        auto = (
            change.auto_mapping
            if change.permission is ExchangePermissionKind.FULL_ACCESS
            and effective is ExchangePermissionOperation.GRANT
            else False
        )
        mutations.append(
            SharedMailboxDelegationMutation(
                mailbox=target.mailbox,
                delegate=target.delegate,
                permission=change.permission,
                operation=effective,
                auto_mapping=auto,
            )
        )
    return tuple(mutations)


def build_scope_mutations(
    targets: tuple[SharedMailboxDelegationTarget, ...],
) -> tuple[SharedMailboxDelegationMutation, ...]:
    ordered: list[SharedMailboxDelegationMutation] = []
    permission_order = (
        ExchangePermissionKind.FULL_ACCESS,
        ExchangePermissionKind.SEND_AS,
        ExchangePermissionKind.SEND_ON_BEHALF,
    )
    for target in targets:
        by_permission = {
            mutation.permission: mutation
            for mutation in build_mutations_for_target(target)
        }
        for permission in permission_order:
            mutation = by_permission.get(permission)
            if mutation is not None:
                ordered.append(mutation)
    return tuple(ordered)


def planned_change_label(
    permission: ExchangePermissionKind,
    operation: ExchangePermissionOperation,
    *,
    currently_granted: bool,
) -> str:
    if operation is ExchangePermissionOperation.NO_CHANGE:
        return "No change"
    effective, _ = classify_permission_change(
        permission,
        operation,
        currently_granted=currently_granted,
        auto_mapping=True,
    )
    if effective is ExchangePermissionOperation.GRANT:
        return "Grant"
    if effective is ExchangePermissionOperation.REMOVE:
        return "Remove"
    if currently_granted:
        return "Already granted"
    return "Already absent"


def current_state_label(granted: bool) -> str:
    return "Granted" if granted else "Not granted"
