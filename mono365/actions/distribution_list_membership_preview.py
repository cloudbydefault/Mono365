"""Action Center / Studio preview helpers for Distribution List membership."""

from __future__ import annotations

from mono365.actions.distribution_list_membership import (
    ADD_MEMBER_LABEL,
    ALREADY_MEMBER_LABEL,
    ALREADY_NOT_MEMBER_LABEL,
    ALL_ALREADY_MEMBERS_MESSAGE,
    ALL_ALREADY_NOT_MEMBERS_MESSAGE,
    ALL_SATISFIED_MESSAGE,
    REMOVE_MEMBER_LABEL,
    DistributionListMembershipChangeKind,
    DistributionListMembershipScope,
    membership_target_object_id,
)
from mono365.actions.plan import ActionPlanTarget, TargetEligibility
from mono365.actions.targets import ActionTarget, ActionTargetOrigin


def format_distribution_list_membership_preview_summary(
    scope: DistributionListMembershipScope,
) -> str:
    add_ids = {g.exchange_identity.casefold() for g in scope.add_groups}
    remove_ids = {g.exchange_identity.casefold() for g in scope.remove_groups}
    user_ids = {t.user.object_id.casefold() for t in scope.targets}
    add_mutations = sum(
        1
        for item in scope.mutations
        if item.change_kind is DistributionListMembershipChangeKind.ADD
    )
    remove_mutations = sum(
        1
        for item in scope.mutations
        if item.change_kind is DistributionListMembershipChangeKind.REMOVE
    )
    already_member = sum(
        1
        for t in scope.targets
        if t.change_kind is DistributionListMembershipChangeKind.ADD
        and t.current_is_member
        and not t.block_reason
    )
    already_absent = sum(
        1
        for t in scope.targets
        if t.change_kind is DistributionListMembershipChangeKind.REMOVE
        and not t.current_is_member
        and not t.block_reason
    )
    blocked = sum(1 for t in scope.targets if t.block_reason)
    lines = [
        "DISTRIBUTION LIST MEMBERS",
        "",
        f"Add membership to: {len(add_ids)}",
        f"Remove membership from: {len(remove_ids)}",
        f"Users: {len(user_ids)}",
        "",
        f"Add as member: {add_mutations}",
        f"Remove membership: {remove_mutations}",
        f"Already a member: {already_member}",
        f"Already not a member: {already_absent}",
        f"Blocked: {blocked}",
    ]
    satisfied = satisfied_state_message(scope)
    if satisfied:
        lines.extend(["", satisfied])
    return "\n".join(lines)


def satisfied_state_message(scope: DistributionListMembershipScope) -> str | None:
    if scope.mutations:
        return None
    if any(target.block_reason for target in scope.targets):
        return None
    has_add = bool(scope.add_groups)
    has_remove = bool(scope.remove_groups)
    if has_add and has_remove:
        return ALL_SATISFIED_MESSAGE
    if has_add:
        return ALL_ALREADY_MEMBERS_MESSAGE
    if has_remove:
        return ALL_ALREADY_NOT_MEMBERS_MESSAGE
    return ALL_SATISFIED_MESSAGE


def distribution_list_membership_confirmation_summary(
    scope: DistributionListMembershipScope,
) -> str:
    add_count = len(scope.add_groups)
    remove_count = len(scope.remove_groups)
    user_count = len({t.user.object_id.casefold() for t in scope.targets})
    add_mutations = sum(
        1
        for item in scope.mutations
        if item.change_kind is DistributionListMembershipChangeKind.ADD
    )
    remove_mutations = sum(
        1
        for item in scope.mutations
        if item.change_kind is DistributionListMembershipChangeKind.REMOVE
    )
    lines = [
        f"{add_mutations} membership add(s)",
        f"{remove_mutations} membership removal(s)",
        f"{add_count} add distribution list(s)",
        f"{remove_count} remove distribution list(s)",
        f"{user_count} user(s)",
        "",
        format_distribution_list_membership_preview_summary(scope),
    ]
    return "\n".join(lines)


def plan_targets_for_dl_membership_scope(
    scope: DistributionListMembershipScope,
) -> tuple[ActionPlanTarget, ...]:
    rows: list[ActionPlanTarget] = []
    for target in scope.targets:
        action_target = ActionTarget(
            target_type="exchange_group_membership",
            object_id=membership_target_object_id(
                target.group.exchange_identity,
                target.user.object_id,
                target.change_kind,
            ),
            display_name=target.group.display_name,
            user_principal_name=target.user.user_principal_name,
            origin=ActionTargetOrigin.TOOL_LIVE,
            exchange_mailbox_identity=target.group.exchange_identity,
            exchange_delegate_identity=target.user.exchange_identity,
            exchange_delegate_display_name=target.user.display_name,
        )
        if target.block_reason:
            rows.append(
                ActionPlanTarget(
                    target=action_target,
                    eligibility=TargetEligibility.BLOCKED_CONFLICT,
                    live_state="Resolved",
                    current_state="Member" if target.current_is_member else "Not a member",
                    planned_change="Blocked",
                    block_reason=target.block_reason,
                )
            )
            continue
        if target.change_kind is DistributionListMembershipChangeKind.REMOVE:
            if not target.current_is_member:
                rows.append(
                    ActionPlanTarget(
                        target=action_target,
                        eligibility=TargetEligibility.NO_CHANGE,
                        live_state="Resolved",
                        current_state="Not a member",
                        planned_change=ALREADY_NOT_MEMBER_LABEL,
                    )
                )
                continue
            rows.append(
                ActionPlanTarget(
                    target=action_target,
                    eligibility=TargetEligibility.ELIGIBLE,
                    live_state="Resolved",
                    current_state="Member",
                    planned_change=REMOVE_MEMBER_LABEL,
                )
            )
            continue
        if target.current_is_member:
            rows.append(
                ActionPlanTarget(
                    target=action_target,
                    eligibility=TargetEligibility.NO_CHANGE,
                    live_state="Resolved",
                    current_state="Member",
                    planned_change=ALREADY_MEMBER_LABEL,
                )
            )
            continue
        rows.append(
            ActionPlanTarget(
                target=action_target,
                eligibility=TargetEligibility.ELIGIBLE,
                live_state="Resolved",
                current_state="Not a member",
                planned_change=ADD_MEMBER_LABEL,
            )
        )
    return tuple(rows)
