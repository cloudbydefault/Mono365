"""Action Center / Studio preview helpers for Distribution List membership."""

from __future__ import annotations

from mono365.actions.distribution_list_membership import (
    ADD_MEMBER_LABEL,
    ALREADY_MEMBER_LABEL,
    ALL_ALREADY_MEMBERS_MESSAGE,
    DistributionListMembershipScope,
    membership_target_object_id,
)
from mono365.actions.plan import ActionPlanTarget, TargetEligibility
from mono365.actions.targets import ActionTarget, ActionTargetOrigin


def format_distribution_list_membership_preview_summary(
    scope: DistributionListMembershipScope,
) -> str:
    group_ids = {t.group.exchange_identity.casefold() for t in scope.targets}
    user_ids = {t.user.object_id.casefold() for t in scope.targets}
    already = sum(1 for t in scope.targets if t.current_is_member and not t.block_reason)
    blocked = sum(1 for t in scope.targets if t.block_reason)
    lines = [
        "DISTRIBUTION LIST MEMBERS",
        "",
        f"Distribution lists: {len(group_ids)}",
        f"Users: {len(user_ids)}",
        "",
        f"Add as member: {len(scope.mutations)}",
        f"Already a member: {already}",
        f"Blocked: {blocked}",
    ]
    if not scope.mutations and already and not blocked:
        lines.extend(["", ALL_ALREADY_MEMBERS_MESSAGE])
    return "\n".join(lines)


def distribution_list_membership_confirmation_summary(
    scope: DistributionListMembershipScope,
) -> str:
    group_count = len({t.group.exchange_identity.casefold() for t in scope.targets})
    user_count = len({t.user.object_id.casefold() for t in scope.targets})
    lines = [
        f"{len(scope.mutations)} membership add(s)",
        f"{group_count} distribution list(s)",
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
                    current_state="Not a member"
                    if not target.current_is_member
                    else "Member",
                    planned_change="Blocked",
                    block_reason=target.block_reason,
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
