"""Domain action engine: plan, preflight, preview, execute."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from mono365.actions.definitions import (
    ACTION_DISABLE_USERS,
    ACTION_REVOKE_SESSIONS,
    capabilities_for_action,
)
from mono365.actions.operations import execute_disable_user, execute_revoke_sessions
from mono365.actions.plan import (
    ActionExecutionResult,
    ActionPlan,
    ActionPlanTarget,
    ActionPreflight,
    ActionStatus,
    ActionTargetResult,
    TargetEligibility,
    TargetOutcome,
    VerificationState,
    new_operation_id,
)
from mono365.actions.registry import ActionRegistry
from mono365.actions.resolution import resolve_manual_users
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.graph.capabilities import GraphCapability
from mono365.graph.models import GraphSession, LiveTargetResolution, ResolutionStatus
from mono365.graph.mutation import GraphMutationClient
from mono365.graph.resolver import LiveTargetResolver
from mono365.graph.users import GraphUsers
from mono365.targets.models import TargetIdentity, TargetType


class ActionEngine:
    def __init__(
        self,
        registry: ActionRegistry,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._registry = registry
        self._clock = clock or datetime.now

    def create_plan(
        self,
        action_id: str,
        session: GraphSession,
    ) -> ActionPlan:
        definition = self._registry.get(action_id)
        if session.operator is None:
            raise ValueError("Operator identity is required for actions.")
        if not session.allows_production_actions:
            raise ValueError("Production actions require deployment authentication.")
        return ActionPlan(
            operation_id=new_operation_id(),
            action_id=definition.action_id,
            action_label=definition.label,
            tenant_id=session.tenant_id,
            operator=session.operator,
            created_at=self._clock(),
            targets=(),
            risk_level=definition.risk_level,
            status=ActionStatus.DRAFT,
            required_capabilities=capabilities_for_action(action_id),
        )

    def add_manual_targets(
        self,
        plan: ActionPlan,
        identifiers: tuple[str, ...],
        users: GraphUsers,
    ) -> ActionPlan:
        targets = resolve_manual_users(identifiers, users)
        merged = _merge_targets(plan.targets, _plan_targets_from_action_targets(targets))
        return plan.with_targets(merged).with_status(ActionStatus.DRAFT)

    def add_snapshot_targets(
        self,
        plan: ActionPlan,
        basket: tuple[TargetIdentity, ...],
        resolver: LiveTargetResolver,
    ) -> ActionPlan:
        action_targets: list[ActionTarget] = []
        for item in basket:
            if item.target_type is not TargetType.USER:
                action_targets.append(
                    ActionTarget(
                        target_type="user",
                        object_id=None,
                        display_name=item.display_name,
                        user_principal_name=item.identifier,
                        origin=ActionTargetOrigin.SNAPSHOT,
                        snapshot_target=item,
                        resolution_error="Only user targets are supported for this action.",
                    )
                )
                continue
            resolution = resolver.resolve(item)
            action_targets.append(_action_target_from_resolution(item, resolution))
        merged = _merge_targets(
            plan.targets,
            _plan_targets_from_action_targets(tuple(action_targets)),
        )
        return plan.with_targets(merged).with_status(ActionStatus.DRAFT)

    def run_preflight(
        self,
        plan: ActionPlan,
        session: GraphSession,
        *,
        users: GraphUsers | None = None,
    ) -> tuple[ActionPlan, ActionPreflight]:
        if not session.allows_production_actions:
            blocked = ActionPreflight(
                ready_for_preview=False,
                blocked_reason="PowerShell test sign-in cannot run production actions.",
                missing_capabilities=plan.required_capabilities,
            )
            return plan.with_status(ActionStatus.BLOCKED), blocked
        if session.tenant_id.casefold() != plan.tenant_id.casefold():
            blocked = ActionPreflight(
                ready_for_preview=False,
                blocked_reason="Authenticated tenant does not match the action plan.",
                missing_capabilities=frozenset(),
            )
            return plan.with_status(ActionStatus.BLOCKED), blocked
        missing = plan.required_capabilities - session.granted_capabilities
        working_plan = plan
        if users is not None and plan.action_id == ACTION_DISABLE_USERS:
            working_plan = _refresh_disable_state(plan, users)
        preview_targets = _preview_targets(working_plan, session, missing)
        plan = plan.with_targets(preview_targets)
        if missing:
            blocked = ActionPreflight(
                ready_for_preview=False,
                blocked_reason="Required action permissions are not available.",
                missing_capabilities=missing,
            )
            return plan.with_status(ActionStatus.BLOCKED), blocked
        if not preview_targets:
            blocked = ActionPreflight(
                ready_for_preview=False,
                blocked_reason="Add at least one target.",
                missing_capabilities=frozenset(),
            )
            return plan.with_status(ActionStatus.BLOCKED), blocked
        if any(
            item.eligibility
            not in {TargetEligibility.ELIGIBLE, TargetEligibility.NO_CHANGE}
            for item in preview_targets
        ):
            blocked = ActionPreflight(
                ready_for_preview=False,
                blocked_reason="Resolve or remove blocked targets before continuing.",
                missing_capabilities=frozenset(),
            )
            return plan.with_status(ActionStatus.BLOCKED), blocked
        preflight = ActionPreflight(
            ready_for_preview=True,
            blocked_reason=None,
            missing_capabilities=frozenset(),
        )
        return plan.with_status(ActionStatus.PREVIEW_READY), preflight

    def mark_confirmed(self, plan: ActionPlan) -> ActionPlan:
        if plan.status is not ActionStatus.PREVIEW_READY:
            raise ValueError("Plan must be preview-ready before confirmation.")
        return plan.with_confirmed()

    def execute(
        self,
        plan: ActionPlan,
        session: GraphSession,
        mutation: GraphMutationClient,
        users: GraphUsers,
    ) -> tuple[ActionPlan, ActionExecutionResult]:
        if plan.execution_started:
            raise ValueError("This operation has already started.")
        if not plan.execute_allowed:
            raise ValueError("Plan is not eligible for execution.")
        if session.tenant_id.casefold() != plan.tenant_id.casefold():
            raise ValueError("Tenant mismatch.")
        if not session.allows_production_actions:
            raise ValueError("Production actions require deployment authentication.")
        missing = plan.required_capabilities - session.granted_capabilities
        if missing:
            raise ValueError("Missing action permissions.")

        running = plan.with_execution_started()
        results: list[ActionTargetResult] = []
        for item in running.targets:
            if item.eligibility is TargetEligibility.NO_CHANGE:
                results.append(
                    ActionTargetResult(
                        target=item.target,
                        outcome=TargetOutcome.NO_CHANGE,
                        verification=VerificationState.NOT_APPLICABLE,
                        pre_state=item.current_state,
                        requested_change=item.planned_change,
                    )
                )
                continue
            if item.eligibility is not TargetEligibility.ELIGIBLE:
                results.append(
                    ActionTargetResult(
                        target=item.target,
                        outcome=TargetOutcome.BLOCKED,
                        verification=VerificationState.NOT_APPLICABLE,
                        safe_error=item.block_reason,
                    )
                )
                continue
            if running.action_id == ACTION_REVOKE_SESSIONS:
                results.append(execute_revoke_sessions(item.target, mutation))
            elif running.action_id == ACTION_DISABLE_USERS:
                results.append(execute_disable_user(item.target, mutation, users))
            else:
                raise ValueError(f"Unsupported action: {running.action_id}")

        outcomes = {result.outcome for result in results}
        if outcomes == {TargetOutcome.SUCCEEDED, TargetOutcome.NO_CHANGE} or outcomes == {
            TargetOutcome.SUCCEEDED
        } or outcomes == {TargetOutcome.NO_CHANGE}:
            status = ActionStatus.SUCCEEDED
        elif TargetOutcome.SUCCEEDED in outcomes or TargetOutcome.NO_CHANGE in outcomes:
            status = ActionStatus.PARTIAL
        else:
            status = ActionStatus.FAILED

        finished = running.with_status(status)
        execution = ActionExecutionResult(
            operation_id=running.operation_id,
            action_id=running.action_id,
            status=status,
            target_results=tuple(results),
            completed_at=self._clock(),
        )
        return finished, execution


def _merge_targets(
    existing: tuple[ActionPlanTarget, ...],
    new_items: tuple[ActionPlanTarget, ...],
) -> tuple[ActionPlanTarget, ...]:
    by_id: dict[str, ActionPlanTarget] = {}
    for item in existing:
        key = _target_key(item.target)
        if key:
            by_id[key] = item
    for item in new_items:
        key = _target_key(item.target)
        if key:
            by_id[key] = item
        elif item.target.input_token:
            by_id[item.target.input_token.casefold()] = item
    return tuple(by_id.values())


def _target_key(target: ActionTarget) -> str | None:
    if target.object_id:
        return target.object_id.casefold()
    return None


def _plan_targets_from_action_targets(
    targets: tuple[ActionTarget, ...],
) -> tuple[ActionPlanTarget, ...]:
    return tuple(
        ActionPlanTarget(
            target=target,
            eligibility=TargetEligibility.BLOCKED_UNRESOLVED,
            live_state="Unresolved",
            current_state="—",
            planned_change="—",
            block_reason=target.resolution_error,
        )
        for target in targets
    )


def _action_target_from_resolution(
    snapshot: TargetIdentity,
    resolution: LiveTargetResolution,
) -> ActionTarget:
    evidence = resolution.evidence or {}
    live_user = evidence.get("user")
    if resolution.status in {
        ResolutionStatus.VERIFIED,
        ResolutionStatus.VERIFIED_CHANGED,
    } and live_user is not None:
        from mono365.graph.models import LiveUser

        if isinstance(live_user, LiveUser):
            return ActionTarget(
                target_type="user",
                object_id=live_user.id,
                display_name=live_user.display_name,
                user_principal_name=live_user.user_principal_name,
                origin=ActionTargetOrigin.SNAPSHOT,
                snapshot_target=snapshot,
                live_user=live_user,
            )
    return ActionTarget(
        target_type="user",
        object_id=None,
        display_name=snapshot.display_name,
        user_principal_name=snapshot.identifier,
        origin=ActionTargetOrigin.SNAPSHOT,
        snapshot_target=snapshot,
        resolution_error=resolution.safe_error or resolution.status.value,
    )


def _preview_targets(
    plan: ActionPlan,
    session: GraphSession,
    missing_capabilities: frozenset[GraphCapability],
) -> tuple[ActionPlanTarget, ...]:
    preview: list[ActionPlanTarget] = []
    operator_id = session.operator.object_id if session.operator else ""
    for item in plan.targets:
        target = item.target
        if missing_capabilities:
            preview.append(
                ActionPlanTarget(
                    target=target,
                    eligibility=TargetEligibility.BLOCKED_PERMISSION,
                    live_state=_live_state(target),
                    current_state="—",
                    planned_change=_planned_change(plan.action_id),
                    block_reason="Required action permissions are not available.",
                )
            )
            continue
        if not target.is_resolved:
            preview.append(
                ActionPlanTarget(
                    target=target,
                    eligibility=TargetEligibility.BLOCKED_UNRESOLVED,
                    live_state="Unresolved",
                    current_state="—",
                    planned_change=_planned_change(plan.action_id),
                    block_reason=target.resolution_error or "Target is unresolved.",
                )
            )
            continue
        if (
            plan.action_id == ACTION_DISABLE_USERS
            and target.object_id
            and target.object_id.casefold() == operator_id.casefold()
        ):
            preview.append(
                ActionPlanTarget(
                    target=target,
                    eligibility=TargetEligibility.BLOCKED_SELF_DISABLE,
                    live_state=_live_state(target),
                    current_state=_account_state(target),
                    planned_change="Disabled",
                    block_reason=(
                        "Mono365 will not disable the currently signed-in operator account."
                    ),
                )
            )
            continue
        if plan.action_id == ACTION_DISABLE_USERS and target.live_user:
            if target.live_user.account_enabled is False:
                preview.append(
                    ActionPlanTarget(
                        target=target,
                        eligibility=TargetEligibility.NO_CHANGE,
                        live_state=_live_state(target),
                        current_state="Disabled",
                        planned_change="Already disabled",
                    )
                )
                continue
        warnings: tuple[str, ...] = ()
        if (
            plan.action_id == ACTION_REVOKE_SESSIONS
            and target.object_id
            and target.object_id.casefold() == operator_id.casefold()
        ):
            warnings = (
                "This target is the signed-in operator; their sessions may be invalidated.",
            )
        preview.append(
            ActionPlanTarget(
                target=target,
                eligibility=TargetEligibility.ELIGIBLE,
                live_state=_live_state(target),
                current_state=_account_state(target)
                if plan.action_id == ACTION_DISABLE_USERS
                else "Sessions active",
                planned_change=_planned_change(plan.action_id),
                warnings=warnings,
            )
        )
    return tuple(preview)


def _live_state(target: ActionTarget) -> str:
    if target.is_resolved:
        return "Resolved"
    return "Unresolved"


def _account_state(target: ActionTarget) -> str:
    if target.live_user and target.live_user.account_enabled is False:
        return "Disabled"
    if target.live_user and target.live_user.account_enabled is True:
        return "Enabled"
    return "Unknown"


def _refresh_disable_state(plan: ActionPlan, users: GraphUsers) -> ActionPlan:
    refreshed: list[ActionPlanTarget] = []
    for item in plan.targets:
        target = item.target
        if not target.object_id:
            refreshed.append(item)
            continue
        try:
            live = users.get(target.object_id)
        except Exception:
            refreshed.append(item)
            continue
        updated = ActionTarget(
            target_type=target.target_type,
            object_id=live.id,
            display_name=live.display_name,
            user_principal_name=live.user_principal_name,
            origin=target.origin,
            snapshot_target=target.snapshot_target,
            live_user=live,
            input_token=target.input_token,
        )
        refreshed.append(
            ActionPlanTarget(
                target=updated,
                eligibility=item.eligibility,
                live_state=item.live_state,
                current_state=item.current_state,
                planned_change=item.planned_change,
                block_reason=item.block_reason,
                warnings=item.warnings,
            )
        )
    return plan.with_targets(tuple(refreshed))


def _planned_change(action_id: str) -> str:
    if action_id == ACTION_REVOKE_SESSIONS:
        return "Revoke sign-in sessions"
    if action_id == ACTION_DISABLE_USERS:
        return "Disabled"
    return "—"
