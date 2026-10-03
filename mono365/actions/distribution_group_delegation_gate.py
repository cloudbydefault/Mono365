"""Global pre-mutation gate for distribution list delegation."""

from __future__ import annotations

from dataclasses import dataclass

from mono365.actions.distribution_group_delegation import (
    GATE_BLOCK_MESSAGE,
    DistributionGroupDelegationMutation,
    DistributionGroupDelegationScope,
    DistributionGroupDelegationTarget,
    DistributionGroupExecutionStep,
    DistributionGroupMembershipMutation,
)
from mono365.actions.shared_mailbox_delegation import exchange_session_matches_frozen
from mono365.actions.distribution_group_delegation_prepare import (
    build_distribution_group_delegation_scope,
)
from mono365.exchange.session import ExchangeSessionService


@dataclass(frozen=True, slots=True)
class DistributionGroupGateResult:
    block_message: str | None
    scope: DistributionGroupDelegationScope | None = None


def _permission_tuple(target: DistributionGroupDelegationTarget) -> tuple[bool, bool]:
    return (target.current_send_as, target.current_send_on_behalf)


def _optional_match(left: str | None, right: str | None) -> bool:
    if not left or not right:
        return True
    return left.casefold() == right.casefold()


def _targets_match(
    left: DistributionGroupDelegationTarget,
    right: DistributionGroupDelegationTarget,
) -> bool:
    return (
        left.group.exchange_identity.casefold()
        == right.group.exchange_identity.casefold()
        and _optional_match(
            left.group.external_directory_object_id,
            right.group.external_directory_object_id,
        )
        and _optional_match(
            left.group.primary_smtp_address,
            right.group.primary_smtp_address,
        )
        and left.group.recipient_type_details.casefold()
        == right.group.recipient_type_details.casefold()
        and left.delegate.object_id.casefold() == right.delegate.object_id.casefold()
        and left.delegate.exchange_identity.casefold()
        == right.delegate.exchange_identity.casefold()
        and _permission_tuple(left) == _permission_tuple(right)
        and left.requested_changes == right.requested_changes
        and left.current_is_member == right.current_is_member
    )


def _membership_mutations_match(
    frozen: tuple[DistributionGroupMembershipMutation, ...],
    live: tuple[DistributionGroupMembershipMutation, ...],
) -> bool:
    if len(frozen) != len(live):
        return False
    for left, right in zip(frozen, live, strict=True):
        if (
            left.group.exchange_identity.casefold()
            != right.group.exchange_identity.casefold()
            or left.delegate.object_id.casefold() != right.delegate.object_id.casefold()
        ):
            return False
    return True


def _execution_steps_match(
    frozen: tuple[DistributionGroupExecutionStep, ...],
    live: tuple[DistributionGroupExecutionStep, ...],
) -> bool:
    if len(frozen) != len(live):
        return False
    for left, right in zip(frozen, live, strict=True):
        if left.kind != right.kind:
            return False
        if left.kind == "membership":
            if left.membership is None or right.membership is None:
                return False
            if (
                left.membership.group.exchange_identity.casefold()
                != right.membership.group.exchange_identity.casefold()
                or left.membership.delegate.object_id.casefold()
                != right.membership.delegate.object_id.casefold()
            ):
                return False
        elif left.kind == "permission":
            if left.permission is None or right.permission is None:
                return False
            if (
                left.permission.group.exchange_identity.casefold()
                != right.permission.group.exchange_identity.casefold()
                or left.permission.delegate.object_id.casefold()
                != right.permission.delegate.object_id.casefold()
                or left.permission.permission != right.permission.permission
                or left.permission.operation != right.permission.operation
            ):
                return False
    return True


def _mutations_match(
    frozen: tuple[DistributionGroupDelegationMutation, ...],
    live: tuple[DistributionGroupDelegationMutation, ...],
) -> bool:
    if len(frozen) != len(live):
        return False
    for left, right in zip(frozen, live, strict=True):
        if (
            left.group.exchange_identity.casefold()
            != right.group.exchange_identity.casefold()
            or left.delegate.object_id.casefold() != right.delegate.object_id.casefold()
            or left.permission != right.permission
            or left.operation != right.operation
        ):
            return False
    return True


def run_distribution_group_delegation_gate(
    frozen: DistributionGroupDelegationScope,
    exchange: ExchangeSessionService,
    *,
    session_tenant_id: str,
    graph_generation: int,
) -> DistributionGroupGateResult:
    if session_tenant_id.casefold() != frozen.tenant_id.casefold():
        return DistributionGroupGateResult(
            "Authenticated tenant does not match the frozen delegation scope."
        )
    if graph_generation != frozen.graph_generation:
        return DistributionGroupGateResult(GATE_BLOCK_MESSAGE)
    if exchange.lifecycle_epoch != frozen.exchange_epoch:
        return DistributionGroupGateResult(GATE_BLOCK_MESSAGE)
    if not exchange.verify_connection_active():
        return DistributionGroupGateResult(GATE_BLOCK_MESSAGE)
    if not exchange.ensure_connected_for_tenant(frozen.tenant_id):
        return DistributionGroupGateResult(GATE_BLOCK_MESSAGE)

    requested_by_pair: dict[tuple[str, str], tuple] = {}
    groups: list = []
    delegates: list = []
    seen_group: set[str] = set()
    seen_delegate: set[str] = set()
    for target in frozen.targets:
        group_key = target.group.exchange_identity.casefold()
        if group_key not in seen_group:
            seen_group.add(group_key)
            groups.append(target.group)
        del_key = target.delegate.object_id.casefold()
        if del_key not in seen_delegate:
            seen_delegate.add(del_key)
            delegates.append(target.delegate)
        requested_by_pair[(group_key, del_key)] = target.requested_changes

    refreshed = build_distribution_group_delegation_scope(
        exchange,
        tenant_id=frozen.tenant_id,
        graph_generation=graph_generation,
        groups=tuple(groups),
        delegates=tuple(delegates),
        requested_by_pair=requested_by_pair,
        add_delegates_as_members=frozen.add_delegates_as_members,
    )
    if refreshed.block_message or refreshed.scope is None:
        return DistributionGroupGateResult(GATE_BLOCK_MESSAGE)

    live_scope = refreshed.scope
    if len(live_scope.targets) != len(frozen.targets):
        return DistributionGroupGateResult(GATE_BLOCK_MESSAGE)
    for frozen_target, live_target in zip(
        frozen.targets, live_scope.targets, strict=True
    ):
        if not _targets_match(frozen_target, live_target):
            return DistributionGroupGateResult(GATE_BLOCK_MESSAGE)
    if frozen.add_delegates_as_members != live_scope.add_delegates_as_members:
        return DistributionGroupGateResult(GATE_BLOCK_MESSAGE)
    if not _mutations_match(frozen.mutations, live_scope.mutations):
        return DistributionGroupGateResult(GATE_BLOCK_MESSAGE)
    if not _membership_mutations_match(
        frozen.membership_mutations, live_scope.membership_mutations
    ):
        return DistributionGroupGateResult(GATE_BLOCK_MESSAGE)
    if not _execution_steps_match(frozen.execution_steps, live_scope.execution_steps):
        return DistributionGroupGateResult(GATE_BLOCK_MESSAGE)
    if live_scope.exchange_epoch != frozen.exchange_epoch:
        return DistributionGroupGateResult(GATE_BLOCK_MESSAGE)
    if not exchange_session_matches_frozen(
        exchange,
        tenant_id=frozen.tenant_id,
        exchange_epoch=frozen.exchange_epoch,
    ):
        return DistributionGroupGateResult(GATE_BLOCK_MESSAGE)
    return DistributionGroupGateResult(None, scope=live_scope)
