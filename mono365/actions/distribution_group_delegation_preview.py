"""Action Center / Studio preview helpers for distribution list delegation."""

from __future__ import annotations

from mono365.actions.distribution_group_delegation import (
    MEMBERSHIP_ALREADY_MEMBER_LABEL,
    DistributionGroupDelegationScope,
    REMOVAL_WARNING,
    dl_membership_target_object_id,
    dl_target_object_id,
)
from mono365.actions.distribution_group_delegation_prepare import (
    target_pair_has_grant_mutation,
)
from mono365.exchange.group_validation import validate_dl_group_membership_mutation
from mono365.exchange.models import ExchangeGroupSnapshot
from mono365.actions.plan import ActionPlanTarget, TargetEligibility
from mono365.actions.shared_mailbox_delegation import (
    ExchangePermissionKind,
    ExchangePermissionOperation,
    permission_label,
)
from mono365.actions.shared_mailbox_delegation_classify import (
    current_state_label,
    planned_change_label,
)
from mono365.actions.targets import ActionTarget, ActionTargetOrigin


def format_distribution_list_preview_summary(
    scope: DistributionGroupDelegationScope,
) -> str:
    group_ids = {t.group.exchange_identity.casefold() for t in scope.targets}
    delegate_ids = {t.delegate.object_id.casefold() for t in scope.targets}
    counts = {
        "grant_send_as": 0,
        "remove_send_as": 0,
        "grant_behalf": 0,
        "remove_behalf": 0,
        "add_membership": 0,
    }
    for mutation in scope.mutations:
        if mutation.permission is ExchangePermissionKind.SEND_AS:
            if mutation.operation is ExchangePermissionOperation.GRANT:
                counts["grant_send_as"] += 1
            else:
                counts["remove_send_as"] += 1
        else:
            if mutation.operation is ExchangePermissionOperation.GRANT:
                counts["grant_behalf"] += 1
            else:
                counts["remove_behalf"] += 1
    counts["add_membership"] = len(scope.membership_mutations)
    lines = [
        "DISTRIBUTION LIST PERMISSIONS",
        "",
        f"Distribution lists: {len(group_ids)}",
        f"Delegates: {len(delegate_ids)}",
        "",
        f"Grant Send As: {counts['grant_send_as']}",
        f"Remove Send As: {counts['remove_send_as']}",
        f"Grant Send on Behalf: {counts['grant_behalf']}",
        f"Remove Send on Behalf: {counts['remove_behalf']}",
        "",
        "Full Access is not available for distribution lists.",
    ]
    if scope.add_delegates_as_members:
        lines.append(f"Add group membership: {counts['add_membership']}")
    else:
        lines.append("Group membership: not requested.")
    return "\n".join(lines)


def distribution_list_confirmation_summary(
    scope: DistributionGroupDelegationScope,
) -> str:
    mutation_count = len(scope.mutations) + len(scope.membership_mutations)
    group_count = len({t.group.exchange_identity.casefold() for t in scope.targets})
    delegate_count = len({t.delegate.object_id.casefold() for t in scope.targets})
    lines = [
        f"{mutation_count} permission change(s)",
        f"{group_count} distribution list(s)",
        f"{delegate_count} delegate(s)",
        "",
        format_distribution_list_preview_summary(scope),
    ]
    if any(m.operation is ExchangePermissionOperation.REMOVE for m in scope.mutations):
        lines.extend(["", REMOVAL_WARNING])
    return "\n".join(lines)


def plan_targets_for_dl_scope(
    scope: DistributionGroupDelegationScope,
) -> tuple[ActionPlanTarget, ...]:
    rows: list[ActionPlanTarget] = []
    permission_order = (
        ExchangePermissionKind.SEND_AS,
        ExchangePermissionKind.SEND_ON_BEHALF,
    )
    current_map = {
        ExchangePermissionKind.SEND_AS: lambda t: t.current_send_as,
        ExchangePermissionKind.SEND_ON_BEHALF: lambda t: t.current_send_on_behalf,
    }
    for target in scope.targets:
        if scope.add_delegates_as_members and target_pair_has_grant_mutation(target):
            rows.append(_membership_plan_target(target))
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
                object_id=dl_target_object_id(
                    target.group.exchange_identity,
                    target.delegate.object_id,
                    permission,
                ),
                display_name=target.group.display_name,
                user_principal_name=target.delegate.user_principal_name,
                origin=ActionTargetOrigin.TOOL_LIVE,
                exchange_mailbox_identity=target.group.exchange_identity,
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
                    warnings=(
                        ("Directory-synchronized group.",)
                        if target.group.is_dir_synced
                        else ()
                    ),
                )
            )
    return tuple(rows)


def _membership_plan_target(target) -> ActionPlanTarget:
    action_target = ActionTarget(
        target_type="exchange_group_membership",
        object_id=dl_membership_target_object_id(
            target.group.exchange_identity,
            target.delegate.object_id,
        ),
        display_name=target.group.display_name,
        user_principal_name=target.delegate.user_principal_name,
        origin=ActionTargetOrigin.TOOL_LIVE,
        exchange_mailbox_identity=target.group.exchange_identity,
        exchange_delegate_identity=target.delegate.exchange_identity,
        exchange_delegate_display_name=target.delegate.display_name,
        exchange_permission_kind=ExchangePermissionKind.GROUP_MEMBERSHIP.value,
    )
    if target.current_is_member:
        return ActionPlanTarget(
            target=action_target,
            eligibility=TargetEligibility.NO_CHANGE,
            live_state="Resolved",
            current_state="Member",
            planned_change=MEMBERSHIP_ALREADY_MEMBER_LABEL,
        )
    snapshot = ExchangeGroupSnapshot(
        identity=target.group.exchange_identity,
        display_name=target.group.display_name,
        primary_smtp_address=target.group.primary_smtp_address,
        recipient_type_details=target.group.recipient_type_details,
        is_dynamic=False,
        external_directory_object_id=target.group.external_directory_object_id,
        is_dir_synced=target.group.is_dir_synced,
        alias=target.group.alias,
    )
    block_reason = validate_dl_group_membership_mutation(
        snapshot,
        frozen_external_directory_object_id=target.group.external_directory_object_id,
    )
    if block_reason:
        return ActionPlanTarget(
            target=action_target,
            eligibility=TargetEligibility.BLOCKED,
            live_state="Resolved",
            current_state="Not a member",
            planned_change="Add",
            block_reason=block_reason,
        )
    return ActionPlanTarget(
        target=action_target,
        eligibility=TargetEligibility.ELIGIBLE,
        live_state="Resolved",
        current_state="Not a member",
        planned_change="Add",
    )
