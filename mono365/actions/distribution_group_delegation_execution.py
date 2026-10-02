"""Batch execution for distribution list permission changes."""

from __future__ import annotations

import time

from mono365.actions.distribution_group_delegation import (
    GATE_BLOCK_MESSAGE,
    DistributionGroupDelegationMutation,
    DistributionGroupDelegationScope,
    dl_mutation_step_label,
    dl_target_object_id,
)
from mono365.actions.distribution_group_delegation_gate import (
    run_distribution_group_delegation_gate,
)
from mono365.actions.operations_distribution_group_permissions import (
    execute_distribution_group_permission_mutation,
)
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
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
            ActionTargetResult(
                target=_target_for_mutation(mutation),
                outcome=TargetOutcome.BLOCKED,
                verification=VerificationState.NOT_APPLICABLE,
                requested_change=dl_mutation_step_label(mutation),
                pre_state="—",
                safe_error=gate.block_message or GATE_BLOCK_MESSAGE,
                step_label=dl_mutation_step_label(mutation),
            )
            for mutation in scope.mutations
        )

    live_scope = gate.scope or scope
    results: list[ActionTargetResult] = []
    systemic_stop = False
    for mutation in live_scope.mutations:
        if systemic_stop:
            results.append(
                ActionTargetResult(
                    target=_target_for_mutation(mutation),
                    outcome=TargetOutcome.SKIPPED,
                    verification=VerificationState.NOT_APPLICABLE,
                    requested_change=dl_mutation_step_label(mutation),
                    pre_state="—",
                    safe_error="Execution stopped after an ambiguous Exchange failure.",
                    step_label=dl_mutation_step_label(mutation),
                )
            )
            continue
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
