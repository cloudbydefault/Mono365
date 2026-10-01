"""Action Center preview helpers for shared mailbox delegation."""

from __future__ import annotations

from mono365.actions.shared_mailbox_delegation import (
    ExchangePermissionKind,
    ExchangePermissionOperation,
    REMOVAL_WARNING,
    SharedMailboxDelegationScope,
    permission_label,
)
from mono365.actions.shared_mailbox_delegation_classify import (
    current_state_label,
    planned_change_label,
)
from mono365.actions.plan import ActionPlanTarget, TargetEligibility
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.actions.shared_mailbox_delegation import target_object_id


def format_shared_mailbox_preview_summary(scope: SharedMailboxDelegationScope) -> str:
    mailbox_ids = {t.mailbox.exchange_identity.casefold() for t in scope.targets}
    delegate_ids = {t.delegate.object_id.casefold() for t in scope.targets}
    counts = {
        "grant_full": 0,
        "remove_full": 0,
        "grant_send_as": 0,
        "remove_send_as": 0,
        "grant_behalf": 0,
        "remove_behalf": 0,
    }
    auto_enabled = False
    for mutation in scope.mutations:
        if mutation.permission is ExchangePermissionKind.FULL_ACCESS:
            if mutation.operation is ExchangePermissionOperation.GRANT:
                counts["grant_full"] += 1
                if mutation.auto_mapping:
                    auto_enabled = True
            else:
                counts["remove_full"] += 1
        elif mutation.permission is ExchangePermissionKind.SEND_AS:
            if mutation.operation is ExchangePermissionOperation.GRANT:
                counts["grant_send_as"] += 1
            else:
                counts["remove_send_as"] += 1
        else:
            if mutation.operation is ExchangePermissionOperation.GRANT:
                counts["grant_behalf"] += 1
            else:
                counts["remove_behalf"] += 1
    lines = [
        "SHARED MAILBOX PERMISSIONS",
        "",
        f"Mailboxes: {len(mailbox_ids)}",
        f"Delegates: {len(delegate_ids)}",
        "",
        f"Grant Full Access: {counts['grant_full']}",
        f"Remove Full Access: {counts['remove_full']}",
        f"Grant Send As: {counts['grant_send_as']}",
        f"Remove Send As: {counts['remove_send_as']}",
        f"Grant Send on Behalf: {counts['grant_behalf']}",
        f"Remove Send on Behalf: {counts['remove_behalf']}",
        "",
    ]
    if auto_enabled:
        lines.append("Auto-mapping: enabled for new Full Access grants")
    else:
        lines.append("Auto-mapping: not applicable")
    lines.append("")
    lines.append("No changes to mailbox ownership or licensing.")
    return "\n".join(lines)


def shared_mailbox_confirmation_summary(
    scope: SharedMailboxDelegationScope,
) -> str:
    mutation_count = len(scope.mutations)
    mailbox_count = len({t.mailbox.exchange_identity.casefold() for t in scope.targets})
    delegate_count = len({t.delegate.object_id.casefold() for t in scope.targets})
    lines = [
        f"{mutation_count} permission change(s)",
        f"{mailbox_count} shared mailbox(es)",
        f"{delegate_count} delegate(s)",
        "",
        format_shared_mailbox_preview_summary(scope),
    ]
    if any(
        m.operation is ExchangePermissionOperation.REMOVE for m in scope.mutations
    ):
        lines.extend(["", REMOVAL_WARNING])
    return "\n".join(lines)


def plan_targets_for_scope(
    scope: SharedMailboxDelegationScope,
) -> tuple[ActionPlanTarget, ...]:
    rows: list[ActionPlanTarget] = []
    permission_order = (
        ExchangePermissionKind.FULL_ACCESS,
        ExchangePermissionKind.SEND_AS,
        ExchangePermissionKind.SEND_ON_BEHALF,
    )
    current_map = {
        ExchangePermissionKind.FULL_ACCESS: lambda t: t.current_full_access,
        ExchangePermissionKind.SEND_AS: lambda t: t.current_send_as,
        ExchangePermissionKind.SEND_ON_BEHALF: lambda t: t.current_send_on_behalf,
    }
    for target in scope.targets:
        change_by_kind = {c.permission: c for c in target.requested_changes}
        for permission in permission_order:
            change = change_by_kind.get(permission)
            if change is None:
                continue
            current = current_map[permission](target)
            planned = planned_change_label(
                permission,
                change.operation,
                currently_granted=current,
            )
            eligibility = TargetEligibility.ELIGIBLE
            if planned in {"No change", "Already granted", "Already absent"}:
                eligibility = TargetEligibility.NO_CHANGE
            action_target = ActionTarget(
                target_type="exchange_permission",
                object_id=target_object_id(
                    target.mailbox.exchange_identity,
                    target.delegate.object_id,
                    permission,
                ),
                display_name=target.mailbox.display_name,
                user_principal_name=target.delegate.user_principal_name,
                origin=ActionTargetOrigin.TOOL_LIVE,
                exchange_mailbox_identity=target.mailbox.exchange_identity,
                exchange_delegate_identity=target.delegate.exchange_identity,
                exchange_delegate_display_name=target.delegate.display_name,
                exchange_permission_kind=permission.value,
            )
            rows.append(
                ActionPlanTarget(
                    target=action_target,
                    eligibility=eligibility,
                    live_state="Resolved",
                    current_state=current_state_label(current),
                    planned_change=planned,
                )
            )
    return tuple(rows)
