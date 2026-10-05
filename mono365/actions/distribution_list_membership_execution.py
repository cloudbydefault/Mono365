"""Batch execution for Distribution List membership add/remove."""

from __future__ import annotations

import time

from mono365.actions.distribution_list_membership import (
    ADD_STEP_LABEL,
    GATE_BLOCK_MESSAGE,
    REMOVE_STEP_LABEL,
    DistributionListMembershipChangeKind,
    DistributionListMembershipMutation,
    DistributionListMembershipScope,
    membership_target_object_id,
)
from mono365.actions.distribution_list_membership_gate import (
    run_distribution_list_membership_gate,
)
from mono365.actions.operations_distribution_list_membership import (
    execute_distribution_list_membership_change,
)
from mono365.actions.plan import ActionTargetResult, TargetOutcome, VerificationState
from mono365.actions.targets import ActionTarget, ActionTargetOrigin
from mono365.exchange.session import ExchangeSessionService


def _step_label(mutation: DistributionListMembershipMutation) -> str:
    if mutation.change_kind is DistributionListMembershipChangeKind.REMOVE:
        return REMOVE_STEP_LABEL
    return ADD_STEP_LABEL


def _target_for_mutation(mutation: DistributionListMembershipMutation) -> ActionTarget:
    return ActionTarget(
        target_type="exchange_group_membership",
        object_id=membership_target_object_id(
            mutation.group.exchange_identity,
            mutation.user.object_id,
            mutation.change_kind,
        ),
        display_name=mutation.group.display_name,
        user_principal_name=mutation.user.user_principal_name,
        origin=ActionTargetOrigin.TOOL_LIVE,
        exchange_mailbox_identity=mutation.group.exchange_identity,
        exchange_delegate_identity=mutation.user.exchange_identity,
        exchange_delegate_display_name=mutation.user.display_name,
    )


def execute_distribution_list_membership_scope(
    scope: DistributionListMembershipScope,
    exchange: ExchangeSessionService,
    *,
    session_tenant_id: str,
    graph_generation: int,
    sleep=time.sleep,
    clock=None,
) -> tuple[ActionTargetResult, ...]:
    gate = run_distribution_list_membership_gate(
        scope,
        exchange,
        session_tenant_id=session_tenant_id,
        graph_generation=graph_generation,
    )
    if gate.block_message:
        message = gate.block_message or GATE_BLOCK_MESSAGE
        return tuple(
            ActionTargetResult(
                target=_target_for_mutation(mutation),
                outcome=TargetOutcome.BLOCKED,
                verification=VerificationState.NOT_APPLICABLE,
                requested_change=_step_label(mutation),
                pre_state="—",
                safe_error=message,
                step_label=_step_label(mutation),
            )
            for mutation in scope.mutations
        )

    live_scope = gate.scope or scope
    results: list[ActionTargetResult] = []
    systemic_stop = False
    for mutation in live_scope.mutations:
        label = _step_label(mutation)
        if systemic_stop:
            results.append(
                ActionTargetResult(
                    target=_target_for_mutation(mutation),
                    outcome=TargetOutcome.SKIPPED,
                    verification=VerificationState.NOT_APPLICABLE,
                    requested_change=label,
                    pre_state="—",
                    safe_error="Execution stopped after an ambiguous Exchange failure.",
                    step_label=label,
                )
            )
            continue
        result = execute_distribution_list_membership_change(
            _target_for_mutation(mutation),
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
