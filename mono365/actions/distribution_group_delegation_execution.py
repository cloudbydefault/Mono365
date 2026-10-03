"""Batch execution for distribution list permission changes."""

from __future__ import annotations

import time

from mono365.actions.distribution_group_delegation import (
    GATE_BLOCK_MESSAGE,
    DistributionGroupDelegationMutation,
    DistributionGroupDelegationScope,
    DistributionGroupMembershipMutation,
    dl_membership_step_label,
    dl_membership_target_object_id,
    dl_mutation_step_label,
    dl_target_object_id,
)
from mono365.actions.distribution_group_delegation_gate import (
    run_distribution_group_delegation_gate,
)
from mono365.actions.operations_distribution_group_membership import (
    execute_distribution_group_membership_mutation,
)
from mono365.actions.operations_distribution_group_permissions import (
    execute_distribution_group_permission_mutation,
)
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.shared_mailbox_delegation import ExchangePermissionKind
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.exchange.session import ExchangeSessionService


def _target_for_mutation(mutation: DistributionGroupDelegationMutation) -> ActionTarget:
    return ActionTarget(
        target_type="exchange_permission",
        object_id=dl_target_object_id(
            mutation.group.exchange_identity,
            mutation.delegate.object_id,
            mutation.permission,
        ),
        display_name=mutation.group.display_name,
        user_principal_name=mutation.delegate.user_principal_name,
        origin=ActionTargetOrigin.TOOL_LIVE,
        exchange_mailbox_identity=mutation.group.exchange_identity,
        exchange_delegate_identity=mutation.delegate.exchange_identity,
        exchange_delegate_display_name=mutation.delegate.display_name,
        exchange_permission_kind=mutation.permission.value,
    )


def _target_for_membership(
    mutation: DistributionGroupMembershipMutation,
) -> ActionTarget:
    return ActionTarget(
        target_type="exchange_group_membership",
        object_id=dl_membership_target_object_id(
            mutation.group.exchange_identity,
            mutation.delegate.object_id,
        ),
        display_name=mutation.group.display_name,
        user_principal_name=mutation.delegate.user_principal_name,
        origin=ActionTargetOrigin.TOOL_LIVE,
        exchange_mailbox_identity=mutation.group.exchange_identity,
        exchange_delegate_identity=mutation.delegate.exchange_identity,
        exchange_delegate_display_name=mutation.delegate.display_name,
        exchange_permission_kind=ExchangePermissionKind.GROUP_MEMBERSHIP.value,
    )


def execute_distribution_group_delegation_scope(
    scope: DistributionGroupDelegationScope,
    exchange: ExchangeSessionService,
    *,
    session_tenant_id: str,
    graph_generation: int,
    sleep=time.sleep,
    clock=None,
) -> tuple[ActionTargetResult, ...]:
    gate = run_distribution_group_delegation_gate(
        scope,
        exchange,
        session_tenant_id=session_tenant_id,
        graph_generation=graph_generation,
    )
    if gate.block_message:
        return tuple(
            _blocked_results_for_steps(scope, gate.block_message or GATE_BLOCK_MESSAGE)
        )

    live_scope = gate.scope or scope
    results: list[ActionTargetResult] = []
    systemic_stop = False
    for step in live_scope.execution_steps:
        if systemic_stop:
            results.append(_skipped_result_for_step(step))
            continue
        if step.kind == "membership" and step.membership is not None:
            target = _target_for_membership(step.membership)
            result = execute_distribution_group_membership_mutation(
                target,
                step.membership,
                exchange,
                frozen_tenant_id=live_scope.tenant_id,
                frozen_exchange_epoch=live_scope.exchange_epoch,
                sleep=sleep,
                clock=clock,
            )
            results.append(result.result)
            if result.systemic_stop:
                systemic_stop = True
            continue
        if step.kind == "permission" and step.permission is not None:
            mutation = step.permission
            target = _target_for_mutation(mutation)
            result = execute_distribution_group_permission_mutation(
                target,
                mutation,
                exchange,
                frozen_tenant_id=live_scope.tenant_id,
                frozen_exchange_epoch=live_scope.exchange_epoch,
                sleep=sleep,
                clock=clock,
            )
            results.append(result.result)
            if result.systemic_stop:
                systemic_stop = True
    return tuple(results)


def _blocked_results_for_steps(
    scope: DistributionGroupDelegationScope,
    message: str,
) -> list[ActionTargetResult]:
    blocked: list[ActionTargetResult] = []
    for step in scope.execution_steps:
        if step.kind == "membership" and step.membership is not None:
            target = _target_for_membership(step.membership)
            label = dl_membership_step_label()
        elif step.kind == "permission" and step.permission is not None:
            target = _target_for_mutation(step.permission)
            label = dl_mutation_step_label(step.permission)
        else:
            continue
        blocked.append(
            ActionTargetResult(
                target=target,
                outcome=TargetOutcome.BLOCKED,
                verification=VerificationState.NOT_APPLICABLE,
                requested_change=label,
                pre_state="—",
                safe_error=message,
                step_label=label,
            )
        )
    return blocked


def _skipped_result_for_step(step) -> ActionTargetResult:
    if step.kind == "membership" and step.membership is not None:
        target = _target_for_membership(step.membership)
        label = dl_membership_step_label()
    elif step.kind == "permission" and step.permission is not None:
        target = _target_for_mutation(step.permission)
        label = dl_mutation_step_label(step.permission)
    else:
        raise ValueError("Invalid execution step.")
    return ActionTargetResult(
        target=target,
        outcome=TargetOutcome.SKIPPED,
        verification=VerificationState.NOT_APPLICABLE,
        requested_change=label,
        pre_state="—",
        safe_error="Execution stopped after an ambiguous Exchange failure.",
        step_label=label,
    )
