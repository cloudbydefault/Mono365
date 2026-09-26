"""Refresh live user state before offboarding discovery."""

from __future__ import annotations

from mono365.actions.definitions import ACTION_OFFBOARD_USERS
from mono365.actions.plan import ActionPlan, ActionPlanTarget, TargetEligibility
from mono365.actions.targets import ActionTarget
from mono365.graph.errors import GraphNetworkError, GraphNotFoundError, GraphPermissionError
from mono365.graph.users import GraphUsers


def refresh_offboarding_plan_targets(
    plan: ActionPlan,
    users: GraphUsers,
) -> ActionPlan:
    if plan.action_id != ACTION_OFFBOARD_USERS:
        return plan
    refreshed: list[ActionPlanTarget] = []
    for item in plan.targets:
        target = item.target
        if target.object_id is None:
            refreshed.append(item)
            continue
        try:
            live = users.get(target.object_id)
        except GraphNotFoundError:
            refreshed.append(
                _blocked_item(
                    item,
                    TargetEligibility.BLOCKED_UNRESOLVED,
                    "User no longer exists in Microsoft 365.",
                )
            )
            continue
        except GraphPermissionError:
            refreshed.append(
                _blocked_item(
                    item,
                    TargetEligibility.BLOCKED_PERMISSION,
                    "Live user state could not be read.",
                )
            )
            continue
        except (GraphNetworkError, Exception):
            refreshed.append(
                _blocked_item(
                    item,
                    TargetEligibility.BLOCKED_UNRESOLVED,
                    "Live user state could not be verified.",
                )
            )
            continue
        updated_target = ActionTarget(
            target_type=target.target_type,
            object_id=live.id,
            display_name=live.display_name,
            user_principal_name=live.user_principal_name,
            origin=target.origin,
            input_token=target.input_token,
            snapshot_target=target.snapshot_target,
            live_user=live,
            resolution_error=target.resolution_error,
        )
        refreshed.append(
            ActionPlanTarget(
                target=updated_target,
                eligibility=item.eligibility,
                live_state=item.live_state,
                current_state=item.current_state,
                planned_change=item.planned_change,
                block_reason=item.block_reason,
                warnings=item.warnings,
            )
        )
    return plan.with_targets(tuple(refreshed))


def _blocked_item(
    item: ActionPlanTarget,
    eligibility: TargetEligibility,
    reason: str,
) -> ActionPlanTarget:
    return ActionPlanTarget(
        target=item.target,
        eligibility=eligibility,
        live_state=item.live_state,
        current_state=item.current_state,
        planned_change=item.planned_change,
        block_reason=reason,
        warnings=item.warnings,
    )
